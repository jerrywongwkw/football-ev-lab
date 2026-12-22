(() => {
  "use strict";

  const LS_PAT_KEY = "fel_gh_pat";
  const LS_FORCE_KEY = "fel_force_sharp";
  const LS_COOLDOWN_KEY = "fel_dispatch_cooldown_until";
  const MAX_WEEKLY_HISTORY = 12;
  const DISPATCH_URL =
    "https://api.github.com/repos/jerrywongwkw/football-ev-lab/actions/workflows/mode1_odds_tracker.yml/dispatches";

  const state = {
    data: null,
    weeklyData: null,
    weeklySelected: { mode1: null, mode2: null, mode3: null },
    expandedIds: new Set(),
    mode1Market: "1X2",
    mode2Pos: "ALL",
    activeTab: "mode1",
    pollTimerId: null,
  };

  const els = {
    modeBadge: document.getElementById("mode-badge"),
    modeBadgeText: document.getElementById("mode-badge-text"),
    topRefreshBtn: document.getElementById("top-refresh-btn"),
    topRefreshSpinner: document.getElementById("top-refresh-spinner"),
    topRefreshLabel: document.getElementById("top-refresh-label"),
    cloudDispatchBtn: document.getElementById("cloud-dispatch-btn"),
    settingsBtn: document.getElementById("settings-btn"),
    toggleAllBtn: document.getElementById("toggle-all-sections-btn"),
    settingsModal: document.getElementById("settings-modal"),
    settingsCloseBtn: document.getElementById("settings-close-btn"),
    patInput: document.getElementById("pat-input"),
    forceSharpCheckbox: document.getElementById("force-sharp-checkbox"),
    patSaveBtn: document.getElementById("pat-save-btn"),
    patClearBtn: document.getElementById("pat-clear-btn"),
    refreshToast: document.getElementById("refresh-toast"),
    refreshToastText: document.getElementById("refresh-toast-text"),
    refreshToastClose: document.getElementById("refresh-toast-close"),
    m1KpiPreview: document.getElementById("m1-kpi-preview"),
    m1MatchesBadge: document.getElementById("m1-matches-badge"),
    matchesThead: document.getElementById("matches-thead"),
    statUpdated: document.getElementById("stat-updated"),
    statTotal: document.getElementById("stat-total"),
    statValueCount: document.getElementById("stat-value-count"),
    statMaxEv: document.getElementById("stat-max-ev"),
    reloadBtn: document.getElementById("reload-btn"),
    statusBanner: document.getElementById("status-banner"),
    confBadge: document.getElementById("conf-badge"),
    confluenceBody: document.getElementById("confluence-body"),
    vbBadge: document.getElementById("vb-badge"),
    valueBetsBody: document.getElementById("value-bets-body"),
    matchesBody: document.getElementById("matches-body"),
    matchesMobileBody: document.getElementById("matches-mobile-body"),
    filterView: document.getElementById("filter-view"),
    filterLeague: document.getElementById("filter-league"),
    filterEv: document.getElementById("filter-ev"),
    filterSteam: document.getElementById("filter-steam"),
    m2VbBadge: document.getElementById("m2-vb-badge"),
    m2VbBody: document.getElementById("m2-vb-body"),
    m2Updated: document.getElementById("m2-updated"),
    m2Sources: document.getElementById("m2-sources"),
    m2Matched: document.getElementById("m2-matched"),
    m2PredBadge: document.getElementById("m2-pred-badge"),
    m2PredictionsBody: document.getElementById("m2-predictions-body"),
    m2PlayersBody: document.getElementById("m2-players-body"),
    m2TeamsBody: document.getElementById("m2-teams-body"),
    m3VbBadge: document.getElementById("m3-vb-badge"),
    m3VbBody: document.getElementById("m3-vb-body"),
    m3Version: document.getElementById("m3-version"),
    m3Logloss: document.getElementById("m3-logloss"),
    m3Status: document.getElementById("m3-status"),
    m3Settled: document.getElementById("m3-settled"),
    m3ModelsBody: document.getElementById("m3-models-body"),
    m3StratBody: document.getElementById("m3-strat-body"),
    m3PredsBody: document.getElementById("m3-preds-body"),
    m3EvoBody: document.getElementById("m3-evo-body"),
    weekly: {
      mode1: {
        badge: document.getElementById("m1-weekly-badge"),
        select: document.getElementById("m1-weekly-select"),
        status: document.getElementById("m1-weekly-status"),
        kpi: document.getElementById("m1-weekly-kpi"),
        tbody: document.getElementById("m1-weekly-tbody"),
        mobile: document.getElementById("m1-weekly-mobile"),
      },
      mode2: {
        badge: document.getElementById("m2-weekly-badge"),
        select: document.getElementById("m2-weekly-select"),
        status: document.getElementById("m2-weekly-status"),
        kpi: document.getElementById("m2-weekly-kpi"),
        tbody: document.getElementById("m2-weekly-tbody"),
        mobile: document.getElementById("m2-weekly-mobile"),
      },
      mode3: {
        badge: document.getElementById("m3-weekly-badge"),
        select: document.getElementById("m3-weekly-select"),
        status: document.getElementById("m3-weekly-status"),
        kpi: document.getElementById("m3-weekly-kpi"),
        tbody: document.getElementById("m3-weekly-tbody"),
        mobile: document.getElementById("m3-weekly-mobile"),
      },
    },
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
    if (!els.statusBanner) return;
    els.statusBanner.textContent = msg;
    els.statusBanner.className = isError ? "status-banner error" : "status-banner";
  }

  function hideBanner() {
    if (!els.statusBanner) return;
    els.statusBanner.className = "status-banner hidden";
  }

  function updateToggleAllLabel() {
    if (!els.toggleAllBtn) return;
    const panel = document.getElementById(`panel-${state.activeTab}`);
    if (!panel) return;
    const cards = Array.from(panel.querySelectorAll("details.collapsible-card"));
    const allOpen = cards.length > 0 && cards.every((d) => d.open);
    els.toggleAllBtn.textContent = allOpen ? "全部摺疊" : "全部展開";
  }

  function setupToggleAll() {
    if (!els.toggleAllBtn) return;
    els.toggleAllBtn.addEventListener("click", () => {
      const panel = document.getElementById(`panel-${state.activeTab}`);
      if (!panel) return;
      const cards = Array.from(panel.querySelectorAll("details.collapsible-card"));
      const anyClosed = cards.some((d) => !d.open);
      cards.forEach((d) => {
        d.open = anyClosed;
      });
      updateToggleAllLabel();
    });
    document.querySelectorAll("details.collapsible-card").forEach((d) => {
      d.addEventListener("toggle", updateToggleAllLabel);
    });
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
        state.activeTab = target;
        Object.entries(panels).forEach(([key, panel]) => {
          if (panel) panel.classList.toggle("hidden", key !== target);
        });
        buttons.forEach((b) => {
          b.classList.toggle("active", b.dataset.tab === target);
        });
        updateToggleAllLabel();
        if (state.weeklyData && (target === "mode1" || target === "mode2" || target === "mode3")) {
          renderWeeklyMode(target);
        }
      });
    });
    updateToggleAllLabel();
  }

  function renderSummary(data) {
    const summary = data.summary || {};
    const hktTime = formatHKT(data.updated_at);
    if (els.statUpdated) els.statUpdated.textContent = hktTime;
    if (els.statTotal) els.statTotal.textContent = String(summary.total_matches ?? 0);
    if (els.statValueCount) els.statValueCount.textContent = String(summary.value_bets_count ?? 0);
    if (els.statMaxEv) els.statMaxEv.textContent = `${Number(summary.max_ev_pct ?? 0).toFixed(2)}%`;
    if (els.m1KpiPreview) {
      els.m1KpiPreview.textContent = `${hktTime} · ${summary.total_matches ?? 0} 場 · 最高 EV ${Number(summary.max_ev_pct ?? 0).toFixed(2)}%`;
    }

    const isMock = String(data.mode || "").toUpperCase() === "MOCK";
    if (els.modeBadgeText) els.modeBadgeText.textContent = isMock ? "MOCK" : "LIVE";
    if (els.modeBadge) {
      els.modeBadge.className = isMock ? "mode-pill is-mock" : "mode-pill is-live";
    }
  }

  function renderValueBets(valueBets, steamMatchIds) {
    if (!els.vbBadge || !els.valueBetsBody) return;
    els.vbBadge.textContent = `${valueBets.length} 筆`;
    if (!valueBets.length) {
      els.valueBetsBody.innerHTML =
        '<div class="coupon-empty">目前無符合 EV ≥ 2.5% 的推薦盤口</div>';
      return;
    }

    const selLabel = { H: "主勝 (H)", D: "和局 (D)", A: "客勝 (A)", O: "大球 (O)", U: "小球 (U)" };
    els.valueBetsBody.innerHTML = valueBets
      .map((vb) => {
        const hasSteam = steamMatchIds.has(vb.match_id);
        const steamBadge = hasSteam ? '<span class="badge-chip warn">STEAM</span>' : "";
        let pickText = selLabel[vb.selection] || escapeHtml(vb.selection);
        if (vb.market === "AH" && vb.line != null) {
          const ln = Number(vb.line);
          const adj = vb.selection === "H" ? ln : -ln;
          pickText = `${vb.selection === "H" ? "主" : "客"} (${adj > 0 ? "+" : ""}${adj})`;
        } else if (vb.market === "HILO" && vb.line != null) {
          pickText = `${vb.selection === "O" ? "大球" : "小球"} (${vb.line})`;
        }
        const fairOddText =
          vb.fair_odds != null
            ? `公平 ${Number(vb.fair_odds).toFixed(2)}`
            : `機率 ${Number(vb.true_prob_pct ?? 0).toFixed(1)}%`;

        return `
          <article class="coupon-card">
            <div class="coupon-top">
              <span>${escapeHtml(vb.league)} · ${formatHKT(vb.kickoff_utc)}</span>
              <span>${steamBadge} <span class="badge-chip src">${escapeHtml(vb.market)}</span></span>
            </div>
            <div class="coupon-teams">
              ${escapeHtml(vb.home_team)}<span class="vs">vs</span>${escapeHtml(vb.away_team)}
            </div>
            <div class="coupon-bottom">
              <div class="coupon-pick">
                <span class="badge-chip pos">${escapeHtml(pickText)}</span>
              </div>
              <div class="coupon-metrics">
                <div class="odds-yellow-box">
                  <span class="odds-yellow">${Number(vb.hkjc_odds).toFixed(2)}</span>
                  <span class="odds-fair-sub">${fairOddText}</span>
                </div>
                <span class="ev-pill">+${Number(vb.ev_pct).toFixed(2)}%</span>
                <span class="kelly-text">K ${Number(vb.kelly_stake_pct).toFixed(2)}%</span>
              </div>
            </div>
          </article>
        `;
      })
      .join("");
  }

  function populateLeagueFilter(matches) {
    if (!els.filterLeague) return;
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
    const pctClass = pct < 0 ? "ev-near" : pct > 0 ? "ev-pos" : "";
    const pctSign = pct > 0 ? "+" : "";
    const probText = probVal != null ? `${(Number(probVal) * 100).toFixed(2)}%` : "--";
    return `
      <div class="mov-row">
        <span>${escapeHtml(label)}</span>
        <span style="color:var(--text-muted)">開 ${Number(moveObj.open).toFixed(2)} → <strong style="color:var(--b365-yellow)">${Number(moveObj.current).toFixed(2)}</strong></span>
        <span class="${pctClass}">${pctSign}${pct.toFixed(2)}%</span>
        <span class="ev-pos">機率 ${probText}</span>
      </div>
    `;
  }

  function _evClass(ev) {
    if (ev >= 0) return "ev-pos";
    if (ev >= -3.0) return "ev-near";
    return "ev-neg";
  }

  function formatFairCell(hkjcOdd, fairOdd, evPct, isBest) {
    if (hkjcOdd == null) return '<span style="color:var(--text-muted)">--</span>';
    const hkStr = Number(hkjcOdd).toFixed(2);
    if (fairOdd == null || evPct == null) {
      return `
        <div class="odds-tile">
          <div class="odds-tile-top"><span class="odds-tile-hk">${hkStr}</span></div>
          <div class="odds-tile-ev" style="color:var(--text-muted)">公平 --</div>
        </div>`;
    }
    const ev = Number(evPct);
    const evSign = ev > 0 ? "+" : "";
    const bestCls = isBest && ev >= 0 ? "best-ev" : "";
    return `
      <div class="odds-tile ${bestCls}">
        <div class="odds-tile-top">
          <span class="odds-tile-hk">${hkStr}</span>
          <span class="odds-tile-sep">/</span>
          <span class="odds-tile-fair">${Number(fairOdd).toFixed(2)}</span>
        </div>
        <div class="odds-tile-ev ${_evClass(ev)}">${evSign}${ev.toFixed(2)}%</div>
      </div>
    `;
  }

  function formatMobileOddsBtn(lbl, hkjcOdd, fairOdd, evPct, isBest) {
    const hkStr = hkjcOdd != null ? Number(hkjcOdd).toFixed(2) : "--";
    if (hkjcOdd == null || fairOdd == null || evPct == null) {
      return `
        <div class="b365-odds-btn">
          <span class="b365-odds-lbl">${escapeHtml(lbl)}</span>
          <span class="b365-odds-hk">${hkStr}</span>
          <span class="b365-odds-ev" style="color:var(--text-muted)">--</span>
        </div>`;
    }
    const ev = Number(evPct);
    const evSign = ev > 0 ? "+" : "";
    const bestCls = isBest && ev >= 0 ? "best-ev" : "";
    return `
      <div class="b365-odds-btn ${bestCls}">
        <span class="b365-odds-lbl">${escapeHtml(lbl)} · 公平${Number(fairOdd).toFixed(2)}</span>
        <span class="b365-odds-hk">${hkStr}</span>
        <span class="b365-odds-ev ${_evClass(ev)}">${evSign}${ev.toFixed(2)}%</span>
      </div>`;
  }

  function _getMarketViewMeta(m, mkt) {
    if (mkt === "AH") {
      const hk = Array.isArray(m.hkjc_ah) && m.hkjc_ah.length === 2 ? m.hkjc_ah : null;
      const fair = Array.isArray(m.fair_ah) && m.fair_ah.length === 2 ? m.fair_ah : null;
      const ev = Array.isArray(m.ev_ah) && m.ev_ah.length === 2 ? m.ev_ah : null;
      const bestEv = ev ? Math.max(Number(ev[0]), Number(ev[1])) : null;
      return {
        hasFair: Boolean(fair),
        bestEv,
        margin: m.hkjc_ah_margin,
        sources: m.ah_ref_sources || [],
        hk,
        fair,
        ev,
        line: m.ah_line,
      };
    }
    if (mkt === "OU25") {
      const hk = Array.isArray(m.hkjc_ou) && m.hkjc_ou.length === 2 ? m.hkjc_ou : null;
      const fair = Array.isArray(m.fair_ou) && m.fair_ou.length === 2 ? m.fair_ou : null;
      const ev = Array.isArray(m.ev_ou) && m.ev_ou.length === 2 ? m.ev_ou : null;
      const bestEv = ev ? Math.max(Number(ev[0]), Number(ev[1])) : null;
      return {
        hasFair: Boolean(fair),
        bestEv,
        margin: m.hkjc_ou_margin,
        sources: m.ou_ref_sources || [],
        hk,
        fair,
        ev,
        line: m.ou_line,
      };
    }
    const hk = m.hkjc_1x2 || m.hkjc_had || null;
    const fair = m.fair_1x2 || null;
    const ev = m.ev_1x2 || null;
    return {
      hasFair: Boolean(fair),
      bestEv: m.best_ev_pct != null ? Number(m.best_ev_pct) : null,
      margin: m.hkjc_margin_pct,
      sources: m.ref_sources || [],
      hk,
      fair,
      ev,
      line: null,
    };
  }

  function setupMode1MarketTabs() {
    const btns = document.querySelectorAll(".m1-mkt-btn");
    btns.forEach((btn) => {
      btn.addEventListener("click", () => {
        state.mode1Market = btn.dataset.mkt || "1X2";
        btns.forEach((b) => {
          b.classList.toggle("active", b.dataset.mkt === state.mode1Market);
        });
        renderMatches();
      });
    });
  }

  function _buildDetailHtml(m) {
    const movHad = (m.movement && m.movement.had) || {};
    const movHilo = (m.movement && m.movement.hilo) || {};
    const probHad = (m.true_probs && m.true_probs.had) || {};
    const probHilo = (m.true_probs && m.true_probs.hilo) || {};
    const hiloLine = m.hkjc_hilo
      ? `[${m.hkjc_hilo.line}] ${Number(m.hkjc_hilo.O).toFixed(2)} / ${Number(m.hkjc_hilo.U).toFixed(2)}`
      : "--";
    const fairHiloLine = m.fair_hilo
      ? `公平 ${Number(m.fair_hilo.O).toFixed(2)} / ${Number(m.fair_hilo.U).toFixed(2)}`
      : "暫無外圍配對";
    const ahSummary = m.hkjc_ah
      ? `AH [${m.ah_line}] ${Number(m.hkjc_ah[0]).toFixed(2)}/${Number(m.hkjc_ah[1]).toFixed(2)}` +
        (m.fair_ah ? ` (公平 ${Number(m.fair_ah[0]).toFixed(2)}/${Number(m.fair_ah[1]).toFixed(2)})` : "")
      : "AH 無";

    return `
      <div class="detail-grid">
        <div class="detail-box">
          <div class="detail-box-title">主客和 (HAD) 賠率變動與去水機率</div>
          ${formatMovementRow("主勝 (H)", movHad.H, probHad.H)}
          ${formatMovementRow("和局 (D)", movHad.D, probHad.D)}
          ${formatMovementRow("客勝 (A)", movHad.A, probHad.A)}
        </div>
        <div class="detail-box">
          <div class="detail-box-title">大小球 (${hiloLine} · ${fairHiloLine}) · ${escapeHtml(ahSummary)}</div>
          ${formatMovementRow("大球 (O)", movHilo.O, probHilo.O)}
          ${formatMovementRow("小球 (U)", movHilo.U, probHilo.U)}
        </div>
      </div>
    `;
  }

  function renderMatches() {
    if (!state.data || !els.matchesBody) return;
    const matches = state.data.matches || [];
    const mkt = state.mode1Market || "1X2";
    const valueIds = new Set((state.data.value_bets || []).map((v) => v.match_id));

    if (els.matchesThead) {
      if (mkt === "AH") {
        els.matchesThead.innerHTML = `
          <tr>
            <th>聯賽 / 開賽 (HKT)</th>
            <th>對賽隊伍</th>
            <th class="num-c">盤口線 (主)</th>
            <th class="num-c">上盤/主 馬會 vs 公平</th>
            <th class="num-c">下盤/客 馬會 vs 公平</th>
            <th class="num-c">抽水% / 來源</th>
            <th class="num-r">明細</th>
          </tr>`;
      } else if (mkt === "OU25") {
        els.matchesThead.innerHTML = `
          <tr>
            <th>聯賽 / 開賽 (HKT)</th>
            <th>對賽隊伍</th>
            <th class="num-c">球線</th>
            <th class="num-c">大球 (2.5) 馬會 vs 公平</th>
            <th class="num-c">小球 (2.5) 馬會 vs 公平</th>
            <th class="num-c">抽水% / 來源</th>
            <th class="num-r">明細</th>
          </tr>`;
      } else {
        els.matchesThead.innerHTML = `
          <tr>
            <th>聯賽 / 開賽 (HKT)</th>
            <th>對賽隊伍</th>
            <th class="num-c">主 (H) 馬會 vs 公平</th>
            <th class="num-c">和 (D) 馬會 vs 公平</th>
            <th class="num-c">客 (A) 馬會 vs 公平</th>
            <th class="num-c">抽水% / 來源</th>
            <th class="num-r">明細</th>
          </tr>`;
      }
    }

    const viewMode = els.filterView ? els.filterView.value : "ALL";
    const league = els.filterLeague ? els.filterLeague.value : "ALL";
    const onlyEv = els.filterEv ? els.filterEv.checked : false;
    const onlySteam = els.filterSteam ? els.filterSteam.checked : false;

    const decorated = matches
      .map((m) => ({ m, meta: _getMarketViewMeta(m, mkt) }))
      .filter(({ m, meta }) => {
        if (viewMode === "MATCHED" && !meta.hasFair) return false;
        if (viewMode === "POS_EV" && (meta.bestEv == null || meta.bestEv < 0.0)) return false;
        if (viewMode === "NEAR_FAIR" && (meta.bestEv == null || meta.bestEv < -3.0)) return false;
        if (league !== "ALL" && m.league !== league) return false;
        if (onlyEv && !valueIds.has(m.match_id)) return false;
        if (onlySteam && !m.steam_alert) return false;
        return true;
      });

    decorated.sort((a, b) => {
      const aHas = a.meta.bestEv != null;
      const bHas = b.meta.bestEv != null;
      if (aHas && !bHas) return -1;
      if (!aHas && bHas) return 1;
      if (aHas && bHas) return Number(b.meta.bestEv) - Number(a.meta.bestEv);
      const aHk = a.meta.hk != null;
      const bHk = b.meta.hk != null;
      if (aHk !== bHk) return aHk ? -1 : 1;
      return String(a.m.kickoff_utc || "").localeCompare(String(b.m.kickoff_utc || ""));
    });

    if (els.m1MatchesBadge) {
      const matchedInMkt = matches.filter((m) => _getMarketViewMeta(m, mkt).hasFair).length;
      els.m1MatchesBadge.textContent = `${decorated.length} 場（已配對 ${matchedInMkt}）`;
    }

    if (!decorated.length) {
      els.matchesBody.innerHTML =
        '<tr><td colspan="7" class="empty-cell">無符合篩選條件的賽事（可切換「全部馬會賽事」查看所有盤口）</td></tr>';
      if (els.matchesMobileBody) {
        els.matchesMobileBody.innerHTML =
          '<div class="coupon-empty" style="margin:12px;">無符合篩選條件的賽事（可切換「全部馬會賽事」查看所有盤口）</div>';
      }
      return;
    }

    const srcLabels = {
      odds_api: "OddsAPI",
      polymarket: "Poly",
      kalshi: "Kalshi",
      espn: "ESPN",
      mock_pinnacle: "Mock",
    };

    const desktopHtml = [];
    const mobileHtml = [];

    decorated.forEach(({ m, meta }) => {
      const marginText =
        meta.margin != null ? `水 ${Number(meta.margin).toFixed(1)}%` : "--";
      const srcs = meta.sources || [];
      const srcHtml = srcs.length
        ? srcs
            .map((s) => `<span class="badge-chip src">${escapeHtml(srcLabels[s] || s)}</span>`)
            .join(" ")
        : '<span style="color:var(--text-muted);font-size:10px;">無外圍</span>';

      const badges = [];
      if (valueIds.has(m.match_id)) badges.push('<span class="badge-chip pos">+EV</span>');
      if (m.steam_alert) badges.push('<span class="badge-chip warn">STEAM</span>');

      const isExpanded = state.expandedIds.has(m.match_id);
      const detailInner = isExpanded ? _buildDetailHtml(m) : "";

      let desktopCells = "";
      let mobileOdds = "";
      let linePill = "";

      if (mkt === "AH") {
        const lineStr =
          meta.line != null
            ? `${Number(meta.line) > 0 ? "+" : ""}${Number(meta.line).toFixed(2)}`
            : "--";
        linePill = `<span class="badge-chip">${escapeHtml(lineStr)}</span>`;
        const hk = meta.hk || [];
        const fair = meta.fair || [];
        const ev = meta.ev || [];
        const bestIdx = ev.length === 2 ? (ev[0] >= ev[1] ? 0 : 1) : -1;
        desktopCells = `
          <td class="num-c"><span class="badge-chip">${escapeHtml(lineStr)}</span></td>
          <td class="num-c">${formatFairCell(hk[0], fair[0], ev[0], bestIdx === 0)}</td>
          <td class="num-c">${formatFairCell(hk[1], fair[1], ev[1], bestIdx === 1)}</td>
        `;
        mobileOdds = `
          <div class="b365-match-odds-group cols-2">
            ${formatMobileOddsBtn(`主(${lineStr})`, hk[0], fair[0], ev[0], bestIdx === 0)}
            ${formatMobileOddsBtn("客", hk[1], fair[1], ev[1], bestIdx === 1)}
          </div>
        `;
      } else if (mkt === "OU25") {
        const lineStr = meta.line != null ? Number(meta.line).toFixed(1) : "--";
        linePill = `<span class="badge-chip">${escapeHtml(lineStr)}</span>`;
        const hk = meta.hk || [];
        const fair = meta.fair || [];
        const ev = meta.ev || [];
        const bestIdx = ev.length === 2 ? (ev[0] >= ev[1] ? 0 : 1) : -1;
        desktopCells = `
          <td class="num-c"><span class="badge-chip">${escapeHtml(lineStr)}</span></td>
          <td class="num-c">${formatFairCell(hk[0], fair[0], ev[0], bestIdx === 0)}</td>
          <td class="num-c">${formatFairCell(hk[1], fair[1], ev[1], bestIdx === 1)}</td>
        `;
        mobileOdds = `
          <div class="b365-match-odds-group cols-2">
            ${formatMobileOddsBtn(`大(${lineStr})`, hk[0], fair[0], ev[0], bestIdx === 0)}
            ${formatMobileOddsBtn(`細(${lineStr})`, hk[1], fair[1], ev[1], bestIdx === 1)}
          </div>
        `;
      } else {
        const hk = meta.hk || {};
        const fair = meta.fair || {};
        const ev = meta.ev || {};
        const bestSide = m.best_side;
        desktopCells = `
          <td class="num-c">${formatFairCell(hk.H, fair.H, ev.H, bestSide === "H")}</td>
          <td class="num-c">${formatFairCell(hk.D, fair.D, ev.D, bestSide === "D")}</td>
          <td class="num-c">${formatFairCell(hk.A, fair.A, ev.A, bestSide === "A")}</td>
        `;
        mobileOdds = `
          <div class="b365-match-odds-group cols-3">
            ${formatMobileOddsBtn("主", hk.H, fair.H, ev.H, bestSide === "H")}
            ${formatMobileOddsBtn("和", hk.D, fair.D, ev.D, bestSide === "D")}
            ${formatMobileOddsBtn("客", hk.A, fair.A, ev.A, bestSide === "A")}
          </div>
        `;
      }

      desktopHtml.push(`
        <tr>
          <td style="white-space:nowrap;">
            <div style="font-weight:700;">${escapeHtml(m.league)}</div>
            <div class="tabular" style="font-size:11px;color:var(--text-muted);">${formatHKT(m.kickoff_utc)}</div>
          </td>
          <td>
            <div style="font-weight:700;">${escapeHtml(m.home_team)} <span style="color:var(--text-muted);font-weight:400;">vs</span> ${escapeHtml(m.away_team)}</div>
            <div style="margin-top:3px;display:flex;gap:4px;">${badges.join("")}</div>
          </td>
          ${desktopCells}
          <td class="num-c">
            <div class="tabular" style="font-size:11px;margin-bottom:3px;">${marginText}</div>
            <div style="display:flex;flex-wrap:wrap;justify-content:center;gap:3px;">${srcHtml}</div>
          </td>
          <td class="num-r">
            <button type="button" data-toggle="${escapeHtml(m.match_id)}" class="detail-btn toggle-detail">
              ${isExpanded ? "收合" : "明細"}
            </button>
          </td>
        </tr>
        ${isExpanded ? `<tr><td colspan="7" class="detail-panel">${detailInner}</td></tr>` : ""}
      `);

      mobileHtml.push(`
        <div class="b365-match-row">
          <div class="b365-match-main">
            <div class="b365-match-info">
              <div class="b365-match-meta">
                <span>${formatHKT(m.kickoff_utc)}</span>
                <span>·</span>
                <span>${escapeHtml(m.league)}</span>
                ${linePill}
                ${badges.join("")}
              </div>
              <div class="b365-match-teams">
                ${escapeHtml(m.home_team)} <span style="color:var(--text-muted);font-weight:400;">vs</span> ${escapeHtml(m.away_team)}
              </div>
              <div class="b365-match-sub">
                <span class="tabular">${marginText}</span>
                ${srcHtml}
                <button type="button" data-toggle="${escapeHtml(m.match_id)}" class="detail-btn toggle-detail" style="min-height:28px;padding:0 8px;margin-left:auto;">
                  ${isExpanded ? "收合" : "明細"}
                </button>
              </div>
            </div>
            ${mobileOdds}
          </div>
          ${isExpanded ? `<div class="detail-panel" style="border-radius:6px;">${detailInner}</div>` : ""}
        </div>
      `);
    });

    els.matchesBody.innerHTML = desktopHtml.join("");
    if (els.matchesMobileBody) {
      els.matchesMobileBody.innerHTML = mobileHtml.join("");
    }

    document.querySelectorAll(".toggle-detail").forEach((btn) => {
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
        '<tr><td colspan="7" class="empty-cell">尚無球員評分資料</td></tr>';
      return;
    }

    const posCls = { GK: "gk", DF: "df", MF: "mf", FW: "fw" };
    els.m2PlayersBody.innerHTML = filtered
      .map((p) => `
        <tr>
          <td>
            <div style="font-weight:700;">${escapeHtml(p.player_name)}</div>
            <div style="font-size:11px;color:var(--text-muted);">${escapeHtml(p.team_title)}</div>
          </td>
          <td class="num-c"><span class="badge-chip ${posCls[p.pos_group] || ""}">${escapeHtml(p.pos_group)}</span></td>
          <td class="num-r">${p.minutes != null ? p.minutes : "--"}</td>
          <td class="num-r" style="font-weight:800;color:var(--b365-yellow);">${Number(p.rating ?? 0).toFixed(2)}</td>
          <td class="num-r">${Number(p.attack_score ?? 0).toFixed(1)}</td>
          <td class="num-r">${Number(p.defense_score ?? 0).toFixed(1)}</td>
          <td class="num-r">${escapeHtml(formatPlayerMetrics(p))}</td>
        </tr>
      `)
      .join("");
  }

  function renderMode2(data) {
    if (!els.m2Updated || !els.m2PredictionsBody || !els.m2TeamsBody) return;
    const m2 = data.mode2 || null;
    const epl = (m2 && m2.epl) || null;
    if (!m2 || !epl) {
      els.m2Updated.textContent = "--";
      if (els.m2Sources) els.m2Sources.textContent = "--";
      if (els.m2Matched) els.m2Matched.textContent = "--";
      if (els.m2PredBadge) els.m2PredBadge.textContent = "0 場";
      if (els.m2VbBadge) els.m2VbBadge.textContent = "0 筆";
      if (els.m2VbBody) {
        els.m2VbBody.innerHTML = '<div class="coupon-empty">尚未載入模式 2 資料</div>';
      }
      els.m2PredictionsBody.innerHTML =
        '<tr><td colspan="6" class="empty-cell">尚未載入模式 2 資料</td></tr>';
      els.m2TeamsBody.innerHTML =
        '<tr><td colspan="4" class="empty-cell">尚無球隊評分資料</td></tr>';
      renderMode2Players();
      return;
    }

    els.m2Updated.textContent = formatHKT(m2.updated_at);
    const srcLabels = (epl.data_sources || []).map((s) =>
      s === "xgstat" ? "xG Stat" : String(s).toUpperCase()
    );
    if (els.m2Sources) els.m2Sources.textContent = srcLabels.length ? srcLabels.join(" + ") : "--";

    const ms = epl.match_stats || {};
    if (els.m2Matched) {
      els.m2Matched.textContent =
        ms.matched_count != null && ms.fpl_with_minutes
          ? `${ms.matched_count} / ${ms.fpl_with_minutes} (${Number(ms.match_rate_pct ?? 0).toFixed(1)}%)`
          : String(epl.ratings_count ?? 0);
    }

    const preds = epl.predictions || [];
    if (els.m2VbBadge && els.m2VbBody) {
      const m2Vbs = [];
      preds.forEach((pr) => {
        (pr.value_bets || []).forEach((vb) => {
          m2Vbs.push({ pr, vb });
        });
      });
      m2Vbs.sort((a, b) => Number(b.vb.ev_pct ?? 0) - Number(a.vb.ev_pct ?? 0));
      els.m2VbBadge.textContent = `${m2Vbs.length} 筆`;
      if (!m2Vbs.length) {
        els.m2VbBody.innerHTML =
          '<div class="coupon-empty">目前無符合 EV ≥ 2.5% 的 Mode 2 投注建議</div>';
      } else {
        els.m2VbBody.innerHTML = m2Vbs
          .map(({ pr, vb }) => `
            <article class="coupon-card">
              <div class="coupon-top">
                <span>EPL · ${formatHKT(pr.kickoff_utc)}</span>
                <span class="badge-chip src">${escapeHtml(vb.market)}</span>
              </div>
              <div class="coupon-teams">
                ${escapeHtml(pr.home_team)}<span class="vs">vs</span>${escapeHtml(pr.away_team)}
              </div>
              <div class="coupon-bottom">
                <div class="coupon-pick">
                  <span class="badge-chip pos">${escapeHtml(vb.selection)}</span>
                </div>
                <div class="coupon-metrics">
                  <div class="odds-yellow-box">
                    <span class="odds-yellow">${Number(vb.hkjc_odds ?? 0).toFixed(2)}</span>
                    <span class="odds-fair-sub">機率 ${Number(vb.model_prob_pct ?? 0).toFixed(1)}%</span>
                  </div>
                  <span class="ev-pill">+${Number(vb.ev_pct ?? 0).toFixed(2)}%</span>
                  <span class="kelly-text">K ${Number(vb.kelly_stake_pct ?? 0).toFixed(2)}%</span>
                </div>
              </div>
            </article>
          `)
          .join("");
      }
    }

    if (els.m2PredBadge) els.m2PredBadge.textContent = `${preds.length} 場`;
    if (!preds.length) {
      els.m2PredictionsBody.innerHTML =
        '<tr><td colspan="6" class="empty-cell">目前無英超未來賽程預測</td></tr>';
    } else {
      els.m2PredictionsBody.innerHTML = preds
        .map((pr) => {
          const lineupBadge = pr.lineup_confirmed
            ? '<span class="badge-chip pos">首發已確認</span>'
            : '<span class="badge-chip">預計首發</span>';
          const hr = pr.home_rating || {};
          const ar = pr.away_rating || {};
          const xg = pr.expected_goals || {};
          const p1x2 = pr.probs_1x2 || {};
          const bestVb = (pr.value_bets || [])[0];
          const evHtml = bestVb
            ? `<span class="ev-pos" style="font-weight:700;">${escapeHtml(bestVb.market)} ${escapeHtml(bestVb.selection)} +${Number(bestVb.ev_pct).toFixed(2)}%</span> <span style="color:var(--b365-yellow);">(${Number(bestVb.kelly_stake_pct).toFixed(2)}%)</span>`
            : '<span style="color:var(--text-muted)">無 ≥2.5% 正 EV</span>';
          return `
            <tr>
              <td>
                <div style="font-weight:700;">${escapeHtml(pr.home_team)} <span style="color:var(--text-muted);font-weight:400;">vs</span> ${escapeHtml(pr.away_team)}</div>
                <div style="font-size:11px;color:var(--text-muted);margin-top:2px;">${formatHKT(pr.kickoff_utc)} ${lineupBadge}</div>
              </td>
              <td class="num-c">${Number(hr.attack ?? 50).toFixed(1)}/${Number(hr.defense ?? 50).toFixed(1)} vs ${Number(ar.attack ?? 50).toFixed(1)}/${Number(ar.defense ?? 50).toFixed(1)}</td>
              <td class="num-c" style="color:var(--b365-yellow);font-weight:700;">${Number(xg.home ?? 0).toFixed(2)} - ${Number(xg.away ?? 0).toFixed(2)}</td>
              <td class="num-c">${(Number(p1x2.H ?? 0) * 100).toFixed(1)}% / ${(Number(p1x2.D ?? 0) * 100).toFixed(1)}% / ${(Number(p1x2.A ?? 0) * 100).toFixed(1)}%</td>
              <td class="num-c">${(Number(pr.prob_over25 ?? 0) * 100).toFixed(1)}%</td>
              <td class="num-r">${evHtml}</td>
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
        '<tr><td colspan="4" class="empty-cell">尚無球隊評分資料</td></tr>';
    } else {
      els.m2TeamsBody.innerHTML = teamRows
        .map(([name, r]) => `
          <tr>
            <td style="font-weight:700;">${escapeHtml(name)}</td>
            <td class="num-r ev-pos">${Number(r.attack ?? 0).toFixed(1)}</td>
            <td class="num-r" style="color:#7dd3fc;">${Number(r.defense ?? 0).toFixed(1)}</td>
            <td class="num-r" style="font-weight:800;color:var(--b365-yellow);">${Number(r.overall ?? 0).toFixed(1)}</td>
          </tr>
        `)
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
          b.classList.toggle("active", b.dataset.pos === state.mode2Pos);
        });
        renderMode2Players();
      });
    });
  }

  function showRefreshToast(text, isWarning = false) {
    if (!els.refreshToast || !els.refreshToastText) return;
    els.refreshToastText.textContent = text;
    els.refreshToast.className = isWarning ? "toast-bar warn" : "toast-bar";
  }

  function formatRefreshSummary(data) {
    const timeStr = formatHKT(data.updated_at);
    const meta = data.refresh_meta || {};
    let sharpDesc = "外圍狀態未知";
    if (meta.sharp_skip_reason === "mock") {
      sharpDesc = "免費多源即時模式";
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
      els.cloudDispatchBtn.innerHTML = '觸發雲端<span class="hide-xs">重抓</span>';
    }
  }

  function setupCloudSettingsModal() {
    if (!els.settingsBtn || !els.settingsModal) return;
    els.settingsBtn.addEventListener("click", () => {
      if (els.patInput) els.patInput.value = localStorage.getItem(LS_PAT_KEY) || "";
      if (els.forceSharpCheckbox) {
        els.forceSharpCheckbox.checked = localStorage.getItem(LS_FORCE_KEY) === "true";
      }
      els.settingsModal.classList.remove("hidden");
    });
    const closeModal = () => els.settingsModal.classList.add("hidden");
    if (els.settingsCloseBtn) els.settingsCloseBtn.addEventListener("click", closeModal);
    els.settingsModal.addEventListener("click", (e) => {
      if (e.target === els.settingsModal) closeModal();
    });
    if (els.patSaveBtn) {
      els.patSaveBtn.addEventListener("click", () => {
        const val = els.patInput ? els.patInput.value.trim() : "";
        if (val) {
          localStorage.setItem(LS_PAT_KEY, val);
        } else {
          localStorage.removeItem(LS_PAT_KEY);
        }
        if (els.forceSharpCheckbox) {
          localStorage.setItem(LS_FORCE_KEY, String(els.forceSharpCheckbox.checked));
        }
        updateCloudControls();
        closeModal();
        showRefreshToast(val ? "已於本機 localStorage 儲存雲端觸發設定。" : "已清除本機 PAT。");
      });
    }
    if (els.patClearBtn) {
      els.patClearBtn.addEventListener("click", () => {
        localStorage.removeItem(LS_PAT_KEY);
        localStorage.removeItem(LS_FORCE_KEY);
        if (els.patInput) els.patInput.value = "";
        if (els.forceSharpCheckbox) els.forceSharpCheckbox.checked = false;
        updateCloudControls();
        closeModal();
        showRefreshToast("已清除本機瀏覽器內的 PAT 與設定。");
      });
    }
    if (els.refreshToastClose && els.refreshToast) {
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
    if (els.cloudDispatchBtn) {
      els.cloudDispatchBtn.disabled = true;
      els.cloudDispatchBtn.textContent = "送出中...";
    }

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
          loadWeeklyHistory();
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
        '<div class="coupon-empty">目前無 ≥ 2 個模式同方向正 EV 共振賽事</div>';
      return;
    }

    const selLabel = { H: "主勝 (H)", D: "和局 (D)", A: "客勝 (A)", O: "大球 (O)", U: "小球 (U)" };
    els.confluenceBody.innerHTML = items
      .map((c) => {
        const riskTag = c.mode3_calibrating ? '<span class="badge-chip warn">M3校準中</span>' : "";
        const evList = Object.entries(c.mode_evs || {})
          .map(([m, ev]) => `${m.toUpperCase()} +${Number(ev).toFixed(2)}%`)
          .join(" · ");
        return `
          <article class="coupon-card conf">
            <div class="coupon-top">
              <span>${formatHKT(c.kickoff_utc)} · ${escapeHtml(evList)}</span>
              <span>${riskTag} <span class="badge-chip warn">${escapeHtml(c.level)}</span></span>
            </div>
            <div class="coupon-teams">
              ${escapeHtml(c.home_team)}<span class="vs">vs</span>${escapeHtml(c.away_team)}
            </div>
            <div class="coupon-bottom">
              <div class="coupon-pick">
                <span class="badge-chip src">${escapeHtml(c.market)}</span>
                <span class="badge-chip pos">${selLabel[c.selection] || escapeHtml(c.selection)}</span>
              </div>
              <div class="coupon-metrics">
                ${c.hkjc_odds ? `<div class="odds-yellow-box"><span class="odds-yellow">@${Number(c.hkjc_odds).toFixed(2)}</span></div>` : ""}
                <span class="ev-pill">+${Number(c.weighted_ev_pct ?? c.avg_ev_pct ?? 0).toFixed(2)}%</span>
                <span class="kelly-text">K ${Number(c.kelly_stake_pct ?? 0).toFixed(2)}%</span>
              </div>
            </div>
          </article>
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
      if (els.m3Logloss) els.m3Logloss.textContent = "--";
      if (els.m3Status) els.m3Status.innerHTML = '<span class="badge-chip">尚未載入</span>';
      if (els.m3Settled) els.m3Settled.textContent = "--";
      if (els.m3VbBadge) els.m3VbBadge.textContent = "0 筆";
      if (els.m3VbBody) els.m3VbBody.innerHTML = '<div class="coupon-empty">尚未載入模式 3 資料</div>';
      return;
    }

    els.m3Version.textContent = m3.champion_version || "--";
    const metrics = m3.metrics || {};
    const llStr = metrics.log_loss != null ? Number(metrics.log_loss).toFixed(4) : "--";
    const mktLlStr = metrics.market_log_loss != null ? Number(metrics.market_log_loss).toFixed(4) : "--";
    if (els.m3Logloss) els.m3Logloss.textContent = `${llStr} vs ${mktLlStr}`;

    const isBeating = m3.benchmark_status === "BEATING_MARKET";
    if (els.m3Status) {
      els.m3Status.innerHTML = isBeating
        ? '<span class="badge-chip pos">跑贏 Pinnacle 基準</span>'
        : '<span class="badge-chip warn">校準中（尚未跑贏 Pinnacle 收盤）</span>';
    }

    const st = m3.settlement || {};
    if (els.m3Settled) {
      els.m3Settled.textContent = `${st.settled_bets ?? 0} 筆 / ${Number(st.roi_pct ?? 0).toFixed(2)}% / CLV ${Number(st.avg_clv_pct ?? 0).toFixed(2)}%`;
    }

    const preds = m3.predictions || [];
    if (els.m3VbBadge && els.m3VbBody) {
      const m3Vbs = preds.filter((pr) => Boolean(pr.best_selection));
      els.m3VbBadge.textContent = `${m3Vbs.length} 筆`;
      if (!m3Vbs.length) {
        els.m3VbBody.innerHTML =
          '<div class="coupon-empty">目前無符合 EV ≥ 2.5% 的 Mode 3 投注建議</div>';
      } else {
        els.m3VbBody.innerHTML = m3Vbs
          .map((pr) => {
            const p = pr.probs_1x2 || {};
            const pSel = (Number(p[pr.best_selection] ?? 0) * 100).toFixed(1);
            return `
              <article class="coupon-card">
                <div class="coupon-top">
                  <span>EPL · ${formatHKT(pr.kickoff_utc)}</span>
                  <span>${!isBeating ? '<span class="badge-chip warn">校準中</span> ' : ""}<span class="badge-chip src">HAD</span></span>
                </div>
                <div class="coupon-teams">
                  ${escapeHtml(pr.home_team)}<span class="vs">vs</span>${escapeHtml(pr.away_team)}
                </div>
                <div class="coupon-bottom">
                  <div class="coupon-pick">
                    <span class="badge-chip pos">${escapeHtml(pr.best_selection)}</span>
                    <span style="font-size:11px;color:var(--text-muted);">機率 ${pSel}%</span>
                  </div>
                  <div class="coupon-metrics">
                    <span class="ev-pill">+${Number(pr.best_ev_pct ?? 0).toFixed(2)}%</span>
                    <span class="kelly-text">K ${Number(pr.kelly_stake_pct ?? 0).toFixed(2)}%</span>
                  </div>
                </div>
              </article>
            `;
          })
          .join("");
      }
    }

    const modelLabels = {
      model_a_dc: "Model A · Dixon-Coles",
      model_b_tree: "Model B · LightGBM",
      ensemble_raw: "Raw Ensemble (A+B)",
      ensemble_calibrated: "溫度校準 Ensemble",
      model_c_market_anchored: "Model C · 市場先驗錨定",
      market_baseline: "Pinnacle 收盤基準",
    };
    const modelEntries = Object.entries(m3.all_models || {});
    if (!modelEntries.length) {
      els.m3ModelsBody.innerHTML = '<tr><td colspan="5" class="empty-cell">尚無回測模型對比資料</td></tr>';
    } else {
      els.m3ModelsBody.innerHTML = modelEntries
        .map(([k, val]) => {
          const m = val || {};
          const rowStyle =
            k === "model_c_market_anchored"
              ? "background:rgba(18,110,81,0.16);"
              : k === "market_baseline"
              ? "background:rgba(255,223,27,0.06);"
              : "";
          return `
            <tr style="${rowStyle}">
              <td style="font-weight:700;">${escapeHtml(modelLabels[k] || k)}</td>
              <td class="num-r" style="color:var(--b365-yellow);font-weight:700;">${Number(m.log_loss ?? 0).toFixed(4)}</td>
              <td class="num-r">${Number(m.brier_score ?? 0).toFixed(4)}</td>
              <td class="num-r">${m.sim_bets ?? 0}</td>
              <td class="num-r">${Number(m.sim_roi_pct ?? 0).toFixed(2)}%</td>
            </tr>
          `;
        })
        .join("");
    }

    const strat = Object.values(m3.stratified_ev || {});
    if (!strat.length) {
      els.m3StratBody.innerHTML = '<tr><td colspan="3" class="empty-cell">尚無分層 EV 回測資料</td></tr>';
    } else {
      els.m3StratBody.innerHTML = strat
        .map((row) => `
          <tr>
            <td style="font-weight:700;">EV ≥ ${row.threshold_pct}%</td>
            <td class="num-r">${row.vs_ref_bets} 筆 / ${Number(row.vs_ref_roi_pct ?? 0).toFixed(2)}%</td>
            <td class="num-r">${row.vs_close_bets} 筆 / ${Number(row.vs_close_roi_pct ?? 0).toFixed(2)}%</td>
          </tr>
        `)
        .join("");
    }

    if (!preds.length) {
      els.m3PredsBody.innerHTML = '<tr><td colspan="3" class="empty-cell">目前無 Mode 3 賽程預測</td></tr>';
    } else {
      els.m3PredsBody.innerHTML = preds
        .map((pr) => {
          const p = pr.probs_1x2 || {};
          const evHtml = pr.best_selection
            ? `<span class="ev-pos" style="font-weight:700;">${escapeHtml(pr.best_selection)} +${Number(pr.best_ev_pct).toFixed(2)}%</span> <span style="color:var(--b365-yellow);">(${Number(pr.kelly_stake_pct ?? 0).toFixed(2)}%)</span>`
            : '<span style="color:var(--text-muted)">無 ≥2.5% 正 EV</span>';
          return `
            <tr>
              <td>
                <div style="font-weight:700;">${escapeHtml(pr.home_team)} <span style="color:var(--text-muted);font-weight:400;">vs</span> ${escapeHtml(pr.away_team)}</div>
                <div style="font-size:11px;color:var(--text-muted);">${formatHKT(pr.kickoff_utc)}</div>
              </td>
              <td class="num-c">${(Number(p.H ?? 0) * 100).toFixed(1)}% / ${(Number(p.D ?? 0) * 100).toFixed(1)}% / ${(Number(p.A ?? 0) * 100).toFixed(1)}%</td>
              <td class="num-r">${evHtml}</td>
            </tr>
          `;
        })
        .join("");
    }

    const evo = (m3.evolution_log || []).slice().reverse();
    if (!evo.length) {
      els.m3EvoBody.innerHTML = '<tr><td colspan="4" class="empty-cell">尚未執行 Optuna 守門進化</td></tr>';
    } else {
      els.m3EvoBody.innerHTML = evo
        .map((e) => {
          const badge =
            e.decision === "PROMOTED"
              ? '<span class="badge-chip pos">PROMOTED</span>'
              : '<span class="badge-chip">REJECTED</span>';
          return `
            <tr>
              <td>${formatHKT(e.timestamp)}</td>
              <td>${badge}</td>
              <td class="num-r">${Number(e.champion_log_loss ?? 0).toFixed(4)}</td>
              <td class="num-r">${Number(e.challenger_log_loss ?? 0).toFixed(4)} / ${Number(e.challenger_brier ?? 0).toFixed(4)}</td>
            </tr>
          `;
        })
        .join("");
    }
  }

  function formatWeeklyOutcomeBadge(outcome, status) {
    const out = String(outcome || "").toUpperCase();
    const st = String(status || "").toUpperCase();
    if (st !== "SETTLED" || !out) {
      return '<span class="outcome-pill pending">待結算</span>';
    }
    const labels = {
      WIN: ["全贏", "win"],
      HALF_WIN: ["贏半", "win"],
      PUSH: ["走盤", "push"],
      HALF_LOSS: ["輸半", "loss"],
      LOSS: ["全輸", "loss"],
    };
    const [txt, cls] = labels[out] || [out, "pending"];
    return `<span class="outcome-pill ${cls}">${escapeHtml(txt)}</span>`;
  }

  function formatWeekStatusLabel(status) {
    if (status === "CURRENT") return { text: "本週進行中", cls: "badge-chip pos" };
    if (status === "PARTIAL_PENDING") return { text: "部分待結算", cls: "badge-chip warn" };
    return { text: "已封存結算", cls: "badge-chip" };
  }

  function renderWeeklyMode(modeKey) {
    const ui = (els.weekly || {})[modeKey];
    if (!ui || !ui.tbody || !ui.mobile) return;

    const weeklyRoot = state.weeklyData || {};
    const modesObj = weeklyRoot.modes || {};
    const mData =
      modesObj[modeKey] ||
      modesObj[modeKey.toUpperCase()] ||
      weeklyRoot[modeKey] ||
      weeklyRoot[modeKey.toUpperCase()];
    const rawWeeks = (mData && Array.isArray(mData.weeks)) ? mData.weeks : [];
    const weeks = rawWeeks
      .slice()
      .sort((a, b) =>
        String(b.week_start_hkt || b.week_id || "").localeCompare(
          String(a.week_start_hkt || a.week_id || "")
        )
      )
      .slice(0, MAX_WEEKLY_HISTORY);
    if (!weeks.length) {
      if (ui.badge) ui.badge.textContent = "尚無紀錄";
      if (ui.select) ui.select.innerHTML = '<option value="">尚無週期資料</option>';
      if (ui.status) {
        ui.status.textContent = "無紀錄";
        ui.status.className = "badge-chip";
      }
      if (ui.kpi) ui.kpi.innerHTML = "";
      ui.tbody.innerHTML = '<tr><td colspan="8" class="empty-cell">尚無每週過往紀錄（將於每日結算及週一 06:00 HKT 自動更新）</td></tr>';
      ui.mobile.innerHTML = '<div class="coupon-empty">尚無每週過往紀錄</div>';
      return;
    }

    // Default to current week if it has bets, otherwise latest week with bets, else first week
    let selectedId = state.weeklySelected[modeKey];
    if (!selectedId || !weeks.some((w) => w.week_id === selectedId)) {
      const withBets = weeks.find((w) => (w.kpi || {}).total > 0);
      selectedId = (withBets || weeks[0]).week_id;
      state.weeklySelected[modeKey] = selectedId;
    }

    if (ui.select) {
      ui.select.innerHTML = weeks
        .map((w) => {
          const stTxt = w.status === "CURRENT" ? "本週" : (w.status === "PARTIAL_PENDING" ? "補算中" : "已結算");
          const cnt = (w.kpi || {}).total ?? 0;
          const roi = Number((w.kpi || {}).roi_pct ?? 0);
          const roiTxt = cnt > 0 ? ` · ${roi >= 0 ? "+" : ""}${roi.toFixed(1)}%` : "";
          const selAttr = w.week_id === selectedId ? " selected" : "";
          return `<option value="${escapeHtml(w.week_id)}"${selAttr}>[${stTxt}] ${escapeHtml(w.label)} (${cnt}筆${roiTxt})</option>`;
        })
        .join("");
    }

    const week = weeks.find((w) => w.week_id === selectedId) || weeks[0];
    const kpi = week.kpi || {};
    const stInfo = formatWeekStatusLabel(week.status);
    if (ui.status) {
      ui.status.textContent = stInfo.text;
      ui.status.className = stInfo.cls;
    }
    if (ui.badge) {
      const prefix = week.status === "CURRENT" ? "本週" : "已選週";
      const roiVal = Number(kpi.roi_pct ?? 0);
      ui.badge.textContent = kpi.total > 0
        ? `${prefix} ${kpi.total}筆 · ROI ${roiVal >= 0 ? "+" : ""}${roiVal.toFixed(1)}%`
        : `${prefix} 0 筆`;
      ui.badge.className = roiVal > 0 && kpi.settled > 0 ? "summary-badge accent" : "summary-badge";
    }

    if (ui.kpi) {
      const pnl = Number(kpi.total_pnl_unit ?? 0);
      const roi = Number(kpi.roi_pct ?? 0);
      const clvText = kpi.avg_clv_pct !== null && kpi.avg_clv_pct !== undefined
        ? `${Number(kpi.avg_clv_pct) >= 0 ? "+" : ""}${Number(kpi.avg_clv_pct).toFixed(2)}%`
        : "--";
      const pnlCls = pnl > 0 ? "pos" : (pnl < 0 ? "ev-neg" : "");
      ui.kpi.innerHTML = `
        <div class="kpi-box"><div class="kpi-label">總筆數</div><div class="kpi-val">${kpi.total ?? 0}</div></div>
        <div class="kpi-box"><div class="kpi-label">已結算 / 待結算</div><div class="kpi-val">${kpi.settled ?? 0} / ${kpi.pending ?? 0}</div></div>
        <div class="kpi-box"><div class="kpi-label">勝率（含贏半）</div><div class="kpi-val sky">${Number(kpi.win_or_half_rate_pct ?? 0).toFixed(1)}%</div></div>
        <div class="kpi-box"><div class="kpi-label">走盤數</div><div class="kpi-val">${kpi.pushes ?? 0}</div></div>
        <div class="kpi-box"><div class="kpi-label">總損益 (unit)</div><div class="kpi-val ${pnlCls}">${pnl >= 0 ? "+" : ""}${pnl.toFixed(2)}</div></div>
        <div class="kpi-box"><div class="kpi-label">ROI%</div><div class="kpi-val ${pnlCls}">${roi >= 0 ? "+" : ""}${roi.toFixed(2)}%</div></div>
        <div class="kpi-box span-full-mobile"><div class="kpi-label">平均 CLV%</div><div class="kpi-val yellow">${clvText}</div></div>
      `;
    }

    const items = Array.isArray(week.items) ? week.items : [];
    if (!items.length) {
      const emptyMsg =
        week.status === "CURRENT"
          ? "本週暫無紀錄，每逢週一 06:00 HKT 自動結算更新"
          : "此週期暫無紀錄，每逢週一 06:00 HKT 自動結算更新";
      ui.tbody.innerHTML = `<tr><td colspan="8" class="empty-cell">${escapeHtml(emptyMsg)}</td></tr>`;
      ui.mobile.innerHTML = `<div class="coupon-empty">${escapeHtml(emptyMsg)}</div>`;
      return;
    }

    ui.tbody.innerHTML = items
      .map((it) => {
        const lineTxt = it.line ? ` (${escapeHtml(it.line)})` : "";
        const mktTxt = `${escapeHtml(it.market)} ${escapeHtml(it.selection)}${lineTxt}`;
        const oddsTxt = it.odds != null ? Number(it.odds).toFixed(2) : "--";
        const probTxt = it.prob_pct != null ? `${Number(it.prob_pct).toFixed(1)}%` : "--";
        const evVal = it.ev_pct != null ? Number(it.ev_pct) : null;
        const evTxt = evVal != null ? `${evVal >= 0 ? "+" : ""}${evVal.toFixed(2)}%` : "--";
        const evCls = evVal != null ? (evVal > 0 ? "ev-pos" : "ev-neg") : "";
        const pnlVal = it.pnl_unit != null ? Number(it.pnl_unit) : null;
        const pnlTxt = pnlVal != null ? `${pnlVal >= 0 ? "+" : ""}${pnlVal.toFixed(2)}` : "--";
        const pnlCls = pnlVal != null ? (pnlVal > 0 ? "ev-pos" : (pnlVal < 0 ? "ev-neg" : "")) : "";
        return `
          <tr>
            <td>
              <div style="font-weight:700;">${escapeHtml(it.home_team)} <span style="color:var(--text-muted);font-weight:400;">vs</span> ${escapeHtml(it.away_team)}</div>
              <div style="font-size:11px;color:var(--text-muted);margin-top:2px;">${escapeHtml(it.kickoff_hkt || "--")} · ${escapeHtml(it.league || "")}</div>
            </td>
            <td><span class="badge-chip">${mktTxt}</span></td>
            <td class="num-r" style="color:var(--b365-yellow);font-weight:700;">${oddsTxt}</td>
            <td class="num-r">${probTxt}</td>
            <td class="num-r ${evCls}">${evTxt}</td>
            <td class="num-c">${escapeHtml(it.score || "--")}</td>
            <td class="num-c">${formatWeeklyOutcomeBadge(it.outcome, it.status)}</td>
            <td class="num-r ${pnlCls}" style="font-weight:700;">${pnlTxt}</td>
          </tr>
        `;
      })
      .join("");

    ui.mobile.innerHTML = items
      .map((it) => {
        const lineTxt = it.line ? ` (${escapeHtml(it.line)})` : "";
        const mktTxt = `${escapeHtml(it.market)} ${escapeHtml(it.selection)}${lineTxt}`;
        const oddsTxt = it.odds != null ? Number(it.odds).toFixed(2) : "--";
        const probTxt = it.prob_pct != null ? `${Number(it.prob_pct).toFixed(1)}%` : "--";
        const evVal = it.ev_pct != null ? Number(it.ev_pct) : null;
        const evTxt = evVal != null ? `${evVal >= 0 ? "+" : ""}${evVal.toFixed(2)}%` : "--";
        const evCls = evVal != null ? (evVal > 0 ? "ev-pos" : "ev-neg") : "";
        const pnlVal = it.pnl_unit != null ? Number(it.pnl_unit) : null;
        const pnlTxt = pnlVal != null ? `${pnlVal >= 0 ? "+" : ""}${pnlVal.toFixed(2)}u` : "--";
        const pnlCls = pnlVal != null ? (pnlVal > 0 ? "ev-pos" : (pnlVal < 0 ? "ev-neg" : "")) : "";
        return `
          <div class="weekly-mobile-card">
            <div class="weekly-mobile-top">
              <div style="min-width:0;">
                <div class="b365-match-teams">${escapeHtml(it.home_team)} vs ${escapeHtml(it.away_team)}</div>
                <div class="weekly-mobile-meta">
                  <span>${escapeHtml(it.kickoff_hkt || "--")}</span>
                  <span>· ${escapeHtml(it.league || "")}</span>
                  <span>· 比分 ${escapeHtml(it.score || "--")}</span>
                </div>
              </div>
              ${formatWeeklyOutcomeBadge(it.outcome, it.status)}
            </div>
            <div class="weekly-mobile-metrics">
              <div class="weekly-metric-cell"><span class="weekly-metric-lbl">盤口</span><span style="font-weight:700;">${mktTxt}</span></div>
              <div class="weekly-metric-cell"><span class="weekly-metric-lbl">賠率 / 機率</span><span style="color:var(--b365-yellow);font-weight:700;">${oddsTxt} <span style="color:var(--text-muted);font-weight:400;">(${probTxt})</span></span></div>
              <div class="weekly-metric-cell"><span class="weekly-metric-lbl">EV%</span><span class="${evCls}" style="font-weight:700;">${evTxt}</span></div>
              <div class="weekly-metric-cell"><span class="weekly-metric-lbl">損益</span><span class="${pnlCls}" style="font-weight:700;">${pnlTxt}</span></div>
            </div>
          </div>
        `;
      })
      .join("");
  }

  function renderAllWeeklyHistory() {
    ["mode1", "mode2", "mode3"].forEach((mk) => {
      try {
        renderWeeklyMode(mk);
      } catch (err) {
        const ui = (els.weekly || {})[mk];
        if (ui && ui.tbody) {
          ui.tbody.innerHTML = `<tr><td colspan="8" class="empty-cell">週報渲染失敗（${escapeHtml(err.message)}）</td></tr>`;
        }
      }
    });
  }

  function setupWeeklySelectors() {
    ["mode1", "mode2", "mode3"].forEach((mk) => {
      const sel = ((els.weekly || {})[mk] || {}).select;
      if (!sel) return;
      sel.addEventListener("change", () => {
        state.weeklySelected[mk] = sel.value;
        renderWeeklyMode(mk);
      });
    });
  }

  async function loadWeeklyHistory() {
    try {
      const resp = await fetch(`./data/weekly_history.json?t=${Date.now()}`, {
        cache: "no-store",
      });
      if (!resp.ok) {
        state.weeklyData = null;
      } else {
        state.weeklyData = await resp.json();
      }
    } catch (_err) {
      state.weeklyData = null;
    }
    renderAllWeeklyHistory();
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
      if (
        els.filterView &&
        !(data.matches || []).some((m) => Boolean(m.fair_1x2 || m.fair_ah || m.fair_ou))
      ) {
        els.filterView.value = "ALL";
      }
      renderMatches();
      try {
        renderMode2(data);
      } catch (m2Err) {
        showBanner(`模式 2 資料渲染失敗（${m2Err.message}）。`, true);
      }
      try {
        renderMode3(data);
      } catch (m3Err) {
        showBanner(`模式 3 資料渲染失敗（${m3Err.message}）。`, true);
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
  setupToggleAll();
  setupMode1MarketTabs();
  setupMode2Filters();
  setupWeeklySelectors();
  setupCloudSettingsModal();
  updateCloudControls();
  if (els.reloadBtn) {
    els.reloadBtn.addEventListener("click", () => {
      loadDashboard(true);
      loadWeeklyHistory();
    });
  }
  if (els.topRefreshBtn) {
    els.topRefreshBtn.addEventListener("click", () => {
      loadDashboard(true);
      loadWeeklyHistory();
    });
  }
  if (els.cloudDispatchBtn) els.cloudDispatchBtn.addEventListener("click", triggerCloudDispatch);
  if (els.filterView) els.filterView.addEventListener("change", renderMatches);
  if (els.filterLeague) els.filterLeague.addEventListener("change", renderMatches);
  if (els.filterEv) els.filterEv.addEventListener("change", renderMatches);
  if (els.filterSteam) els.filterSteam.addEventListener("change", renderMatches);

  loadDashboard(false);
  loadWeeklyHistory();
})();
