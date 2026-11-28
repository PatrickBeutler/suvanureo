/* BGer Radar – single-page app (no build step). Talks to the JSON API in server.py. */
(() => {
  "use strict";

  // ---------- storage (may be unavailable) ----------
  const store = {
    get(k, d) { try { const v = localStorage.getItem("bgr." + k); return v === null ? d : JSON.parse(v); } catch { return d; } },
    set(k, v) { try { localStorage.setItem("bgr." + k, JSON.stringify(v)); } catch { /* ignore */ } },
  };

  const state = {
    lang: store.get("lang", "de"),
    user: store.get("user", "Max Mustermann"),
    view: "dashboard",
    tabs: store.get("tabs", []),          // [{id, docket}]
    active: store.get("active", null),
    filters: null,
    rows: [], total: 0,
    stats: null, meta: null,
    details: {},                            // decision_id -> detail
    chats: {},                              // decision_id -> [{role, content, actions}]
    summaryLang: {},                        // decision_id -> 'de' | 'fr'
    summaryForm: {},                        // decision_id -> 'A' | 'B' | 'C'
    job: null, pollTimer: null,
    settings: null,
  };
  if (state.user === "Patrick Beutler") { state.user = "Max Mustermann"; store.set("user", state.user); }

  // ---------- helpers ----------
  const $ = (s, el = document) => el.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const T = () => window.I18N[state.lang];
  function t(key, vars = {}) {
    let s = T()[key] ?? window.I18N.de[key] ?? key;
    if (typeof s === "string") for (const [k, v] of Object.entries(vars)) s = s.replaceAll("{" + k + "}", v);
    return s;
  }
  const locale = () => (state.lang === "fr" ? "fr-CH" : "de-CH");
  function fmtDate(iso) {
    if (!iso) return "–";
    const d = new Date(String(iso).length <= 10 ? iso + "T00:00:00" : iso);
    return isNaN(d) ? esc(iso) : d.toLocaleDateString(locale(), { day: "2-digit", month: "2-digit", year: "numeric" });
  }
  function fmtDateTime(iso) {
    if (!iso) return "–";
    const d = new Date(iso);
    return isNaN(d) ? esc(iso) : d.toLocaleString(locale(), { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" });
  }
  const isoDate = (d) => d.toISOString().slice(0, 10);
  function addDays(iso, n) { const d = new Date(iso + "T00:00:00Z"); d.setUTCDate(d.getUTCDate() + n); return isoDate(d); }
  const initials = (name) => name.split(/\s+/).filter(Boolean).slice(0, 2).map((p) => p[0].toUpperCase()).join("") || "?";
  const firstName = (name) => (name.split(/\s+/)[0] || name);

  async function api(path, opts = {}) {
    const res = await fetch(path, {
      ...opts,
      headers: { "Content-Type": "application/json", "X-User": encodeURIComponent(state.user), ...(opts.headers || {}) },
      body: opts.body && typeof opts.body !== "string" ? JSON.stringify(opts.body) : opts.body,
    });
    let data = {};
    try { data = await res.json(); } catch { /* empty */ }
    if (!res.ok) { const e = new Error(data.error || res.statusText); e.status = res.status; throw e; }
    return data;
  }

  function toast(msg, kind = "ok", ms = 5000) {
    const el = document.createElement("div");
    el.className = "toast " + kind;
    el.textContent = msg;
    $("#toasts").appendChild(el);
    setTimeout(() => el.remove(), ms);
  }

  function statusBadge(status) { return `<span class="badge st-${esc(status)}">${esc(t("st_" + status))}</span>`; }
  function whoHtml(tr) {
    if (!tr) return `<span class="who">–</span>`;
    if (!tr.decision_block) return `<span class="who">🤖 ${esc(t("whoAi"))}</span>`;
    if (tr.decided_by) return `<span class="who">👤 <b>${esc(tr.decided_by)}</b></span>`;
    return `<span class="who">👤 ${esc(t("whoReference"))}</span>`;
  }
  const outcomeLabel = (o) => (o ? (T().outcomes[o] || o) : "–");
  const langLabel = (l) => (l ? (T().langs[l] || l) : "–");

  // ---------- static texts / header ----------
  function applyStaticTexts() {
    document.documentElement.lang = state.lang;
    document.querySelectorAll("[data-i18n]").forEach((el) => { el.textContent = t(el.dataset.i18n); });
    document.querySelectorAll("[data-i18n-title]").forEach((el) => { el.title = t(el.dataset.i18nTitle); });
    document.querySelectorAll(".langswitch button").forEach((b) => b.classList.toggle("active", b.dataset.lang === state.lang));
    $("#userChip").innerHTML = `<span class="avatar">${esc(initials(state.user))}</span><span class="uname">${esc(state.user)}</span>`;
    $("#tabCount").textContent = state.tabs.length || "";
    document.querySelectorAll(".navlink").forEach((b) => b.classList.toggle("active", b.dataset.nav === state.view));
  }

  // ---------- routing ----------
  function go(view, id) {
    const hash = view === "decision" && id ? `#/d/${encodeURIComponent(id)}` : `#/${view}`;
    if (location.hash !== hash) location.hash = hash; else route();
  }
  function route() {
    const h = location.hash.replace(/^#\/?/, "");
    if (h.startsWith("d/")) { openTab(decodeURIComponent(h.slice(2)), null, false); state.view = "decision"; }
    else if (h === "decision") state.view = "decision";
    else if (h === "browser") state.view = "browser";
    else if (h === "settings") state.view = "settings";
    else state.view = "dashboard";
    render();
  }
  function render() {
    applyStaticTexts();
    if (state.view === "dashboard") renderDashboard();
    else if (state.view === "browser") renderBrowser();
    else if (state.view === "decision") renderDecisionView();
    else renderSettings();
  }

  // =====================================================================
  // DASHBOARD
  // =====================================================================
  function defaultFilters() {
    const last = state.meta?.last_date || isoDate(new Date());
    return { from: addDays(last, -6), to: last, status: [], q: "", dlang: "", chamber: "", fulltext: false, sort: "date", dir: "desc", preset: 7 };
  }
  const STATUS_ORDER = ["relevant", "review", "not_relevant"];
  const KPI_STATUS = {
    relevant: ["relevant"],
    relevant_review: ["relevant", "review"],
    review: ["review"],
    not_relevant: ["not_relevant"],
  };
  function statusList(value) {
    const raw = Array.isArray(value) ? value : String(value || "").split(",");
    const found = new Set();
    for (const item of raw) {
      const s = String(item || "").trim();
      if (s === "relevant" || s === "review" || s === "not_relevant") found.add(s);
      else if (s === "pending") found.add("review");
      else if (s === "relevant_review") { found.add("relevant"); found.add("review"); }
    }
    return STATUS_ORDER.filter((s) => found.has(s));
  }
  function bannerPeriod(n) {
    const f = state.filters;
    if (f.preset === 7 || f.preset === 30 || f.preset === 90) return t("bannerLast", { n, d: f.preset });
    return t("bannerRange", { n, from: fmtDate(f.from), to: fmtDate(f.to) });
  }
  function qs(extra = {}) {
    const f = { ...state.filters, ...extra };
    const p = new URLSearchParams();
    for (const k of ["from", "to", "q", "dlang", "chamber", "sort", "dir", "limit", "offset"]) if (f[k] !== undefined && f[k] !== "" && f[k] !== null) p.set(k, f[k]);
    const statuses = statusList(f.status);
    if (statuses.length) p.set("status", statuses.join(","));
    if (f.fulltext) p.set("fulltext", "1");
    return p.toString();
  }

  async function loadDecisions(append = false) {
    const offset = append ? state.rows.length : 0;
    const list = await api("/api/decisions?" + qs({ limit: 50, offset }));
    return { rows: append ? state.rows.concat(list.rows) : list.rows, total: list.total };
  }

  let dashboardRender = 0;
  async function renderDashboard() {
    const renderId = ++dashboardRender;
    const app = $("#app");
    if (!state.filters) state.filters = defaultFilters();
    if (!state.stats) app.innerHTML = `<div class="page"><div class="card card-pad muted">…</div></div>`;
    const query = qs({ chamber: "" });
    let data;
    try { data = await api("/api/stats?" + query); } catch (e) {
      if (renderId !== dashboardRender) return;
      app.innerHTML = `<div class="page"><div class="card card-pad">${esc(e.message)}</div></div>`;
      return;
    }
    if (renderId !== dashboardRender || state.view !== "dashboard" || qs({ chamber: "" }) !== query) return;
    state.stats = data;
    const s = state.stats, m = state.meta || {};
    const hour = new Date().getHours();
    const greet = hour < 12 ? t("goodMorning") : hour < 18 ? t("goodAfternoon") : t("goodEvening");
    state.filters.status = statusList(state.filters.status);
    const open = s.review || 0;

    const weeks = s.weekly || [];
    const maxW = Math.max(1, ...weeks.map((w) => w.total));
    let prevMonth = "";
    const bars = weeks.map((w) => {
      const th = (w.total / maxW) * 100, rh = (w.relevant / maxW) * 100;
      const d = new Date(String(w.week).length <= 10 ? w.week + "T00:00:00" : w.week);
      const key = isNaN(d) ? "" : `${d.getFullYear()}-${d.getMonth()}`;
      const month = key && key !== prevMonth ? d.toLocaleDateString(locale(), { month: "short", year: "numeric" }) : "";
      if (key) prevMonth = key;
      const week = String(w.week).slice(0, 10);
      return `<div class="bar" data-week="${week}" data-tip="${fmtDate(week)}: ${w.relevant}/${w.total}"><div class="t" style="height:${Math.max(th - rh, 0)}%"></div><div class="r" style="height:${rh}%"></div>${month ? `<span class="mlabel">${esc(month)}</span>` : ""}</div>`;
    }).join("") || `<div class="muted small">–</div>`;
    const chambers = s.by_chamber || [];
    const maxC = Math.max(1, ...chambers.map((c) => Number(c.total) || 0));
    const chamberBars = chambers.slice(0, 15).map((c) => {
      const n = Number(c.relevant) || 0;
      const total = Number(c.total) || 0;
      const th = (total / maxC) * 100, rh = (n / maxC) * 100;
      return `<div class="vcol" data-chamber="${esc(c.chamber)}" data-tip="${esc(c.chamber)}: ${n}/${total}"><div class="vplot"><div class="t" style="height:${Math.max(th - rh, 0)}%"></div><div class="r" style="height:${rh}%"></div></div><span class="vname">${esc(c.chamber)}</span></div>`;
    }).join("") || `<div class="muted small">–</div>`;

    app.innerHTML = `
    <div class="page">
      <section class="banner">
        <div>
          <h1>${esc(t("hello", { greet, name: firstName(state.user) }))}<br><span class="hl">${esc(bannerPeriod(s.relevant || 0))}</span></h1>
          <p class="${open ? "open" : ""}">${esc(open ? t("bannerOpen", { n: open }) : t("bannerNone"))}</p>
        </div>
        <div class="banner-side">
          ${esc(t("latestDecision"))}<strong>${fmtDate(m.last_date)}</strong><br>
          ${esc(t("lastImport"))}<strong>${fmtDateTime(m.last_import)}</strong>
        </div>
      </section>

      <section class="card filters">${filtersHtml()}</section>

      <section class="kpis">
        ${kpi("relevant", "k-rel", s.relevant, t("kpiRelevant"), t("kpiRelevantSub", { s: s.summarised || 0 }))}
        ${kpi("relevant_review", "k-both", `<span class="n-rel">${s.relevant || 0}</span><span class="n-plus"> + </span><span class="n-rev">${s.review || 0}</span>`, t("kpiBoth"), t("kpiBothSub"))}
        ${kpi("review", "k-review", s.review, t("kpiReview"), t("kpiReviewSub"))}
        ${kpi("not_relevant", "k-not", s.not_relevant, t("kpiNot"), t("kpiNotSub", { n: s.total || 0 }))}
      </section>

      <section class="insights">
        <div class="card card-pad"><p class="eyebrow">${esc(t("weekly"))}</p>
          <div class="legend"><span><i style="background:var(--line-2)"></i>${esc(t("legendAll"))}</span><span><i style="background:var(--teal)"></i>${esc(t("legendRel"))}</span></div>
          <div class="week-chart"><div class="chart">${bars}</div></div></div>
        <div class="card card-pad"><p class="eyebrow">${esc(t("activity"))}</p>
          <div class="stat-line"><span>${esc(t("imported24h"))}</span><b>${s.imported_24h || 0}</b></div>
          <div class="stat-line"><span>${esc(t("manualDecisions"))}</span><b>${s.manual || 0}</b></div>
          <div class="stat-line"><span>${esc(t("backlogTriage"))}</span><span class="row-gap"><b>${s.pending ?? 0}</b>${!m.engines?.triage ? `<span class="pill pill-grey">${esc(t("notConnected2"))}</span>` : s.pending ? `<button class="btn btn-sm" data-job="triage">${esc(t("runTriage"))}</button>` : ""}</span></div>
          <div class="stat-line"><span>${esc(t("backlogSummaries"))}</span><span class="row-gap"><b>${Math.max(0, (s.relevant || 0) - (s.summarised || 0))}</b>${!m.engines?.summary ? `<span class="pill pill-grey">${esc(t("notConnected2"))}</span>` : (s.relevant || 0) > (s.summarised || 0) ? `<button class="btn btn-sm" data-job="summaries">${esc(t("runSummaries"))}</button>` : ""}</span></div>
        </div>
        <div class="card card-pad">
          <p class="eyebrow">${esc(t("byChamberChart"))}</p>
          <div class="legend"><span><i style="background:var(--line-2)"></i>${esc(t("legendAll"))}</span><span><i style="background:var(--teal)"></i>${esc(t("legendRel"))}</span></div>
          <div class="chart chart-chambers">${chamberBars}</div>
        </div>
        <div class="card card-pad"><p class="eyebrow">${esc(t("byChamber"))}</p>
          <ul class="mini-list">${chambers.slice(0, 15).map((c) => `<li><span title="${esc(c.chamber)}">${esc(c.chamber)}</span><strong>${c.relevant}</strong></li>`).join("") || `<li class="muted">–</li>`}</ul></div>
      </section>
    </div>`;
    bindDashboard();
  }

  let browserRender = 0;
  async function renderBrowser(append = false) {
    const renderId = ++browserRender;
    const app = $("#app");
    if (!state.filters) state.filters = defaultFilters();
    if (state.filters.sort === "score") state.filters.sort = "date";
    state.filters.status = statusList(state.filters.status);
    const keptScroll = append ? $(".table-scroll")?.scrollTop || 0 : 0;
    if (!append && state.total === undefined) app.innerHTML = `<div class="page"><div class="card card-pad muted">…</div></div>`;
    let loaded;
    try { loaded = await loadDecisions(append); } catch (e) {
      if (renderId !== browserRender) return;
      app.innerHTML = `<div class="page"><div class="card card-pad">${esc(e.message)}</div></div>`;
      return;
    }
    if (renderId !== browserRender || state.view !== "browser") return;
    state.rows = loaded.rows;
    state.total = loaded.total;
    const f = state.filters;
    app.innerHTML = `
    <div class="page page-browser">
      <section class="card">
        <div class="filters">${filtersHtml()}</div>
        <div class="table-head"><div><p class="eyebrow">${esc(t("decisions"))}</p><h2>${esc(t("results", { n: state.total }))}</h2></div>
          <div class="presets status-chips">${statusChips(f)}</div></div>
        <div class="table-scroll">${state.rows.length ? tableHtml() : `<div class="empty">${esc(t("noResults"))}</div>`}</div>
        <div class="table-foot"><span>${state.rows.length} / ${state.total}</span>
          ${state.rows.length < state.total ? `<button class="btn btn-sm" id="moreBtn">${esc(t("loadMore"))}</button>` : ""}</div>
      </section>
    </div>`;
    bindBrowser();
    if (keptScroll) { const sc = $(".table-scroll"); if (sc) sc.scrollTop = keptScroll; }
  }

  function filtersHtml() {
    const f = state.filters;
    return `<div class="field"><label for="fFrom">${esc(t("from"))}</label><input class="input" type="date" id="fFrom" value="${esc(f.from)}"></div>
      <div class="field"><label for="fTo">${esc(t("to"))}</label><input class="input" type="date" id="fTo" value="${esc(f.to)}"></div>
      <div class="field"><label title="${esc(t("presetHint"))}">${esc(t("period"))}</label>
        <div class="presets">${[7, 30, 90, 0].map((n) => `<button class="chip ${f.preset === n ? "active" : ""}" data-preset="${n}">${esc(n ? t("last" + n) : t("allTime"))}</button>`).join("")}</div></div>
      ${state.view === "browser" && f.chamber ? `<div class="field"><label>${esc(t("colChamber"))}</label><button type="button" class="chip active chamber" id="clearChamber" title="${esc(t("clearChamber"))}">${esc(f.chamber)} ×</button></div>` : ""}
      <div class="field grow"><label for="fQ">${esc(t("search"))}</label><input class="input" id="fQ" placeholder="${esc(t("searchPh"))}" value="${esc(f.q)}"></div>
      <label class="check"><input type="checkbox" id="fFull" ${f.fulltext ? "checked" : ""}> ${esc(t("fulltext"))}</label>
      <div class="field"><label for="fLang">${esc(t("decisionLang"))}</label>
        <select class="input" id="fLang">${["", "de", "fr", "it"].map((l) => `<option value="${l}" ${f.dlang === l ? "selected" : ""}>${esc(l ? langLabel(l) : t("all"))}</option>`).join("")}</select></div>`;
  }

  function bindFilters(render) {
    const app = $("#app");
    let timer;
    const refresh = () => { clearTimeout(timer); timer = setTimeout(render, 250); };
    $("#fFrom").addEventListener("change", (e) => { state.filters.from = e.target.value; state.filters.preset = null; refresh(); });
    $("#fTo").addEventListener("change", (e) => { state.filters.to = e.target.value; state.filters.preset = null; refresh(); });
    $("#fQ").addEventListener("input", (e) => { state.filters.q = e.target.value; clearTimeout(timer); timer = setTimeout(() => keepFocus("#fQ", render), 400); });
    $("#fFull").addEventListener("change", (e) => { state.filters.fulltext = e.target.checked; refresh(); });
    $("#fLang").addEventListener("change", (e) => { state.filters.dlang = e.target.value; refresh(); });
    $("#clearChamber")?.addEventListener("click", () => { state.filters.chamber = ""; refresh(); });
    app.querySelectorAll("[data-preset]").forEach((b) => b.addEventListener("click", () => {
      const n = Number(b.dataset.preset), last = state.meta?.last_date || isoDate(new Date());
      Object.assign(state.filters, n ? { from: addDays(last, -(n - 1)), to: last, preset: n } : { from: state.meta?.first_date || "2000-01-01", to: last, preset: 0 });
      render();
    }));
  }

  function statusChips() {
    const selected = new Set(statusList(state.filters.status));
    const chips = [["", t("all")], ["relevant", t("st_relevant")], ["review", t("st_review")], ["not_relevant", t("st_not_relevant")]];
    return chips.map(([st, label]) => `<button class="chip ${(!st && selected.size === 0) || (st && selected.has(st)) ? "active" : ""}" data-status="${st}">${esc(label)}</button>`).join("");
  }

  function kpi(status, cls, n, label, sub) {
    return `<button class="kpi ${cls}" data-status="${status}">
      <div class="num">${n ?? 0}</div><div class="lbl">${esc(label)}</div><div class="sub">${esc(sub)}</div></button>`;
  }

  function tableHtml() {
    const f = state.filters;
    const th = (key, label) => {
      if (!key) return `<th>${esc(label)}</th>`;
      const arrow = f.sort === key ? `<span class="arrow">${f.dir === "asc" ? "▲" : "▼"}</span>` : "";
      return `<th class="sortable" data-sort="${key}">${esc(label)} ${arrow}</th>`;
    };
    const sumKey = state.lang === "fr" ? "short_description_fr" : "short_description_de";
    return `<table class="list"><thead><tr>
      ${th("docket", t("colDocket"))}${th("date", t("colDate"))}${th("status", t("colStatus"))}
      ${th(null, t("colTitle"))}${th(null, t("colLang"))}${th(null, t("colWho"))}${th("chamber", t("colChamber"))}
    </tr></thead><tbody>
    ${state.rows.map((r) => `<tr class="row" data-open="${esc(r.decision_id)}" data-docket="${esc(r.docket_number)}">
      <td class="docket">${esc(r.docket_number)}</td>
      <td class="nowrap">${fmtDate(r.decision_date)}</td>
      <td>${statusBadge(r.status)}</td>
      <td class="title-cell"><div class="t">${esc((r.title || "").replace(/,\s*$/, ""))}</div>${r[sumKey] ? `<div class="s">${esc(r[sumKey])}</div>` : ""}</td>
      <td><span class="tag">${esc(r.language || "–")}</span></td>
      <td>${whoHtml(r)}</td>
      <td class="small">${esc(r.chamber || "–")}</td>
    </tr>`).join("")}
    </tbody></table>`;
  }

  function bindDashboard() {
    const app = $("#app");
    bindFilters(renderDashboard);
    app.querySelectorAll(".kpi[data-status]").forEach((b) => b.addEventListener("click", () => {
      state.filters.status = KPI_STATUS[b.dataset.status] || [];
      go("browser");
    }));
    app.querySelectorAll(".week-chart .bar[data-week]").forEach((bar) => bar.addEventListener("click", () => {
      const start = bar.dataset.week;
      const end = addDays(start, 6);
      const from = state.filters.from > start ? state.filters.from : start;
      const to = state.filters.to < end ? state.filters.to : end;
      Object.assign(state.filters, { from, to, preset: null, status: [] });
      go("browser");
    }));
    app.querySelectorAll(".chart-chambers .vcol[data-chamber]").forEach((col) => col.addEventListener("click", () => {
      state.filters.chamber = col.dataset.chamber;
      state.filters.status = [];
      go("browser");
    }));
    app.querySelectorAll("[data-job]").forEach((b) => b.addEventListener("click", () => startJob(b.dataset.job)));
  }

  function bindBrowser() {
    const app = $("#app");
    bindFilters(renderBrowser);
    app.querySelectorAll(".status-chips [data-status]").forEach((b) => b.addEventListener("click", () => {
      const st = b.dataset.status;
      if (!st) state.filters.status = [];
      else {
        const selected = new Set(statusList(state.filters.status));
        if (selected.has(st)) selected.delete(st); else selected.add(st);
        state.filters.status = STATUS_ORDER.filter((s) => selected.has(s));
      }
      renderBrowser();
    }));
    app.querySelectorAll("[data-sort]").forEach((th) => th.addEventListener("click", () => {
      const k = th.dataset.sort;
      if (state.filters.sort === k) state.filters.dir = state.filters.dir === "asc" ? "desc" : "asc";
      else Object.assign(state.filters, { sort: k, dir: k === "docket" ? "asc" : "desc" });
      renderBrowser();
    }));
    app.querySelectorAll("tr[data-open]").forEach((tr) => tr.addEventListener("click", () => openTab(tr.dataset.open, tr.dataset.docket, true)));
    $("#moreBtn")?.addEventListener("click", () => renderBrowser(true));
  }

  async function keepFocus(sel, fn) {
    const el = $(sel), pos = el?.selectionStart;
    await fn();
    const n = $(sel);
    if (n) { n.focus(); try { n.setSelectionRange(pos, pos); } catch { /* ignore */ } }
  }

  // =====================================================================
  // DECISION VIEW (tabs)
  // =====================================================================
  function saveTabs() { store.set("tabs", state.tabs); store.set("active", state.active); }
  function openTab(id, docket, navigate) {
    if (!state.tabs.find((x) => x.id === id)) state.tabs.push({ id, docket: docket || id });
    state.active = id;
    saveTabs();
    if (navigate) go("decision", id);
  }
  function closeTab(id) {
    const i = state.tabs.findIndex((x) => x.id === id);
    if (i < 0) return;
    state.tabs.splice(i, 1);
    delete state.details[id];
    if (state.active === id) state.active = state.tabs[Math.max(0, i - 1)]?.id || null;
    saveTabs();
    state.active ? go("decision", state.active) : go("decision");
  }

  async function getDetail(id, force = false) {
    if (force || !state.details[id]) state.details[id] = await api("/api/decisions/" + encodeURIComponent(id));
    const tab = state.tabs.find((x) => x.id === id);
    if (tab) tab.docket = state.details[id].docket_number;
    return state.details[id];
  }

  async function renderDecisionView() {
    const app = $("#app");
    if (!state.tabs.length) {
      app.innerHTML = `<div class="page"><div class="card empty">${esc(t("noTabs"))}<br><br><button class="btn btn-primary" data-nav="browser">${esc(t("toBrowser"))}</button></div></div>`;
      return;
    }
    if (!state.tabs.find((x) => x.id === state.active)) state.active = state.tabs[0].id;
    const id = state.active;
    let d;
    try { d = await getDetail(id); } catch (e) {
      app.innerHTML = `${tabsHtml()}<div class="page"><div class="card card-pad">${esc(e.message)}</div></div>`;
      bindTabs(); return;
    }
    if (state.view !== "decision" || state.active !== id) return;
    app.innerHTML = `${tabsHtml()}
      <div class="split">
        <section class="card viewer">${viewerHtml(d)}</section>
        <section class="work">
          <div class="card" id="relPanel">${relevanceHtml(d)}</div>
          <div class="card" id="sumPanel">${summaryHtml(d)}</div>
          <div class="card" id="chatPanel">${chatHtml(d)}</div>
        </section>
      </div>`;
    bindTabs();
    bindDecision(d);
    const log = $(".chat-log"); if (log) log.scrollTop = log.scrollHeight;
  }

  function tabStatus(id) {
    const d = state.details[id];
    if (!d) return "review";
    const r = d.triage?.relevance_decision;
    return r === "relevant" ? "relevant" : r === "not_relevant" ? "not_relevant" : "review";
  }
  function tabsHtml() {
    const colors = { relevant: "var(--teal)", not_relevant: "var(--line-3)", review: "var(--orange)", pending: "var(--muted)" };
    return `<div class="tabsbar">${state.tabs.map((x) => `<div class="tab ${x.id === state.active ? "active" : ""}" data-tab="${esc(x.id)}" role="tab">
      <span class="dot" style="background:${colors[tabStatus(x.id)]}"></span>${esc(x.docket)}
      <button class="x" data-close="${esc(x.id)}" aria-label="close">×</button></div>`).join("")}</div>`;
  }
  function bindTabs() {
    document.querySelectorAll("[data-tab]").forEach((el) => el.addEventListener("click", (e) => {
      if (e.target.closest("[data-close]")) return;
      state.active = el.dataset.tab; saveTabs(); go("decision", state.active);
    }));
    document.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", () => closeTab(b.dataset.close)));
  }

  // ----- left: raw data viewer (read-only, like bger.ch) -----
  const HEAD = {
    de: ["Sachverhalt:", "Erwägungen:", "Dispositiv"], fr: ["Faits :", "Considérant en droit :", "Dispositif"],
    it: ["Fatti:", "Diritto:", "Dispositivo"],
  };
  function closing(dispositiv) {   // place, date and signatures after the numbered orders
    const ps = String(dispositiv || "").split(/\n\s*\n/);
    const i = ps.findIndex((p) => /^(Lausanne|Luzern|Lucerne|Losanna|Lucerna)\b/.test(p.trim()));
    return i < 0 ? "" : ps.slice(i).join("\n\n");
  }
  function paras(text) { return String(text || "").split(/\n\s*\n/).map((p) => p.trim()).filter(Boolean).map((p) => `<p>${esc(p)}</p>`).join(""); }

  const RUBRUM_HEAD = /^(Besetzung|Verfahrensbeteiligte|Parteien|Gegenstand|Composition|Participants à la procédure|Parties|Objet|Composizione|Partecipanti al procedimento|Parti|Oggetto)$/i;
  const RUBRUM_VERSUS = /^(gegen|contre|contro|et|und|e)$/i;
  const RUBRUM_APPEAL = /^(Beschwerde|recours|ricorso)\b/i;
  function rubrumHtml(text) {
    const lines = String(text || "")
      .replace(/^(Bundesgericht|Tribunal fédéral|Tribunale federale|Tribunal federal)\s*/gm, "")
      .split(/\n+/).map((l) => l.trim()).filter(Boolean);
    const blocks = [];
    let current = null;
    let headed = false;
    const flush = () => { if (current) { blocks.push(current); current = null; } };
    for (const line of lines) {
      if (RUBRUM_VERSUS.test(line)) { flush(); blocks.push({ kind: "versus", lines: [line] }); continue; }
      if (RUBRUM_HEAD.test(line)) { flush(); headed = true; current = { kind: "section", lines: [line] }; continue; }
      if (!headed) { blocks.push({ kind: "lead", lines: [line] }); continue; }
      if (!current) current = { kind: "body", lines: [] };
      current.lines.push(line);
    }
    flush();
    return blocks.map((b) => {
      if (b.kind === "versus") return `<p class="rubrum-versus">${esc(b.lines[0])}</p>`;
      if (b.kind === "lead") return `<p class="rubrum-lead">${esc(b.lines[0])}</p>`;
      if (b.kind === "body") return `<div class="rubrum-block">${b.lines.map((l) => `<p class="${RUBRUM_APPEAL.test(l) ? "rubrum-appeal" : ""}">${esc(l)}</p>`).join("")}</div>`;
      const [label, ...rest] = b.lines;
      return `<div class="rubrum-block"><p class="rubrum-label">${esc(label || "")}</p>${rest.map((l) => `<p class="${RUBRUM_APPEAL.test(l) ? "rubrum-appeal" : ""}">${esc(l)}</p>`).join("")}</div>`;
    }).join("");
  }

  function docSection(title, inner) {
    if (!inner) return "";
    return `<details class="doc-details" open><summary>${esc(title)}</summary><div class="doc-section">${inner}</div></details>`;
  }

  function viewerHtml(d) {
    const h = HEAD[d.language] || HEAD.de;
    const cons = d.considerations || [];
    const structured = d.rubrum || d.sachverhalt || cons.length || d.dispositiv;
    const considerations = cons.length
      ? cons.map((c) => `<div class="erw" style="margin-left:${(c.depth - 1) * 16}px"><span class="en">${esc(c.e_number)}.</span>${esc(c.text) || ""}</div>`).join("")
      : d.erwaegungen ? paras(d.erwaegungen) : "";
    const orders = d.dispositiv
      ? ((d.dispositiv_orders || []).length
        ? d.dispositiv_orders.map((o, i) => `<div class="order"><b>${i + 1}.</b><span>${esc(o)}</span></div>`).join("") + `<div class="muted" style="margin-top:14px">${paras(closing(d.dispositiv))}</div>`
        : paras(d.dispositiv))
      : "";
    let body;
    if (structured) {
      body = `
        <div class="court-head">Bundesgericht · Tribunal fédéral · Tribunale federale · Tribunal federal</div>
        <details class="doc-details"><summary>${esc(t("details"))}</summary>
          <div class="rubrum">${rubrumHtml(d.rubrum)}</div>
        </details>
        ${d.regeste ? `<h4>Regeste</h4>${paras(d.regeste)}` : ""}
        ${docSection(h[0], d.sachverhalt ? paras(d.sachverhalt) : "")}
        ${docSection(h[1], considerations)}
        ${docSection(h[2], orders)}`;
    } else {
      body = `<p class="muted">${esc(t("noStructure"))}</p><div style="white-space:pre-wrap">${esc(d.full_text || "")}</div>`;
    }
    const cites = (d.citations || []).map((c) => c.cited_decision_id
      ? `<button class="cite linked" data-cite="${esc(c.cited_decision_id)}" data-cdocket="${esc(c.cited_docket || c.cited_ref)}">${esc(c.cited_ref)}</button>`
      : `<span class="cite">${esc(c.cited_ref)}</span>`).join("");
    return `
      <div class="viewer-head">
        <div class="row-gap" style="justify-content:space-between">
          <span class="readonly-note">🔒 ${esc(t("readOnly"))}</span>
          <span class="row-gap">
            ${d.canonical_url ? `<a class="btn btn-sm" href="${esc(d.canonical_url)}" target="_blank" rel="noopener">${esc(t("openOcl"))} ↗</a>` : ""}
            ${d.source_url ? `<a class="btn btn-sm" href="${esc(d.source_url)}" target="_blank" rel="noopener">${esc(t("openBger"))} ↗</a>` : ""}
          </span>
        </div>
        <h2 style="margin-top:10px">${esc((state.lang === "fr" ? d.citation_string_fr : d.citation_string_de) || d.docket_number)}</h2>
        <div class="muted">${esc((d.title || "").replace(/,\s*$/, ""))}</div>
        <div class="meta-grid">
          <div><span>${esc(t("mDecided"))}</span>${fmtDate(d.decision_date)}</div>
          <div><span>${esc(t("mPublished"))}</span>${fmtDate(d.publication_date)}</div>
          <div><span>${esc(t("mLang"))}</span>${esc(langLabel(d.language))}</div>
          <div><span>${esc(t("mChamber"))}</span>${esc(d.chamber || "–")}</div>
          <div><span>${esc(t("mOutcome"))}</span>${esc(outcomeLabel(d.outcome))}</div>
          <div><span>${esc(t("mLower"))}</span>${esc(d.appealed_court_raw || "–")}</div>
        </div>
      </div>
      <div class="doc">${body}
        ${docSection(t("citedDecisions"), cites ? `<div class="cites">${cites}</div>` : "")}
      </div>`;
  }

  // ----- right: relevance -----
  function hitHtml(h) {
    if (h == null || h === "") return "";
    if (typeof h !== "object") return `<span class="hit">${esc(h)}</span>`;
    const matched = h.hit === true || h.status === "matched";
    if (h.status && h.status !== "matched") return "";
    const label = h.id && h.detail ? `${h.id} · ${h.detail}` : (h.term || h.detail || h.evidence || h.id || "");
    if (!label) return "";
    const extra = h.count ? ` ×${h.count}` : "";
    return `<span class="hit${matched ? " hit-on" : ""}" title="${esc(h.excerpt || h.evidence || "")}">${esc(label)}${esc(extra)}</span>`;
  }

  function evidenceHtml(raw) {
    let items = [];
    try { items = Array.isArray(raw) ? raw : (typeof raw === "string" && raw ? JSON.parse(raw) : []); } catch { items = []; }
    if (!items.length) return "";
    return `<div class="evidence">${items.slice(0, 2).map((item) => `<blockquote><span class="loc">${esc(item.location || "")}</span>${esc(item.quote || "")}</blockquote>`).join("")}</div>`;
  }

  function relevanceHtml(d) {
    const tr = d.triage;
    const status = tabStatus(d.decision_id);
    const locked = !!(tr && tr.decision_block);
    const head = `<div class="panel-head"><div><p class="eyebrow">${esc(t("relevance"))}</p></div>
      <div class="row-gap">
        ${locked ? "" : `<button class="btn btn-sm" id="triageBtn">${esc(t("runOneTriage"))}</button>`}
        <button class="btn btn-teal btn-sm" id="relBtn">${esc(t("changeRelevance"))}</button>
      </div></div>`;
    if (!tr) return `${head}<div class="panel-body"><div class="rel-top">${statusBadge("review")}</div><div class="notice">${esc(t("noTriage"))}</div></div>`;
    const rawHits = (tr.classify_rules && (Array.isArray(tr.classify_rules) ? tr.classify_rules.length : tr.classify_rules))
      ? tr.classify_rules : tr.hits;
    let hits = [];
    try { hits = Array.isArray(rawHits) ? rawHits : (typeof rawHits === "string" ? JSON.parse(rawHits) : []); } catch { hits = []; }
    const manual = !!tr.manual;
    const lockLbl = tr.decision_block ? `<span class="lock">🔒 ${esc(manual ? t("locked") : t("lockedRef"))}</span>` : "";
    const issue = tr.classify_issue || "";
    const reason = tr.classify_reason || tr.explanation || tr.reason || "";
    const source = tr.classify_source === "rule" ? t("sourceRule") : tr.classify_source === "apertus" ? t("sourceApertus") : "";
    const hitBlock = hits.length ? `<div class="hits">${hits.slice(0, 12).map(hitHtml).join("")}</div>` : "";
    const evidence = evidenceHtml(tr.classify_evidence);
    const why = (issue || reason)
      ? `<div class="explain">${issue ? `<p class="issue">${esc(issue)}</p>` : ""}${reason ? `<p>${esc(reason)}</p>` : ""}</div>`
      : "";
    const meta = `<dl class="kv">
        ${source ? `<dt>${esc(t("source"))}</dt><dd>${esc(source)}</dd>` : ""}
        <dt>${esc(t("decidedBy"))}</dt><dd>${whoHtml(tr)}</dd>
        <dt>${esc(t("updated"))}</dt><dd>${fmtDateTime(tr.updated_at)}</dd>
        ${(tr.rules_version || tr.classify_rules_version) && !manual ? `<dt>${esc(t("rules"))}</dt><dd>${esc(tr.rules_version || tr.classify_rules_version)}</dd>` : ""}
        ${tr.manual_comment ? `<dt>${esc(t("comment"))}</dt><dd>${esc(tr.manual_comment)}</dd>` : ""}
      </dl>`;
    const score = tr.relevance_score !== null && tr.relevance_score !== undefined
      ? `<div class="rel-score">${Math.round(tr.relevance_score)}<small> / 100</small></div>` : "";
    return `${head}<div class="panel-body">
      <div class="rel-top">${score}${statusBadge(status)} ${lockLbl}</div>
      ${why}
      ${tr.classify_error ? `<p class="notice">${esc(tr.classify_error)}</p>` : ""}
      <details class="fold"><summary>${esc(t("details"))}</summary>${meta}${evidence}${hitBlock}</details>
    </div>`;
  }

  // ----- right: summary -----
  function summaryHtml(d) {
    const s = (d.summaries || [])[0];
    const status = tabStatus(d.decision_id);
    const sl = state.summaryLang[d.decision_id] || state.lang;
    const seg = `<div class="seg"><button data-slang="de" class="${sl === "de" ? "active" : ""}">DE</button><button data-slang="fr" class="${sl === "fr" ? "active" : ""}">FR</button></div>`;
    const locked = !!(s && s.summary_block);
    const head = `<div class="panel-head"><div><p class="eyebrow">${esc(t("summary"))}</p></div>
      <div class="row-gap">${s ? seg : ""}
        ${locked ? "" : `<button class="btn btn-sm" id="genBtn">${esc(t("generate"))}</button>`}
        ${s && !locked ? `<button class="btn btn-sm" id="delBtn">${esc(t("deleteSummary"))}</button>` : ""}
        ${status === "relevant" || s ? `<button class="btn btn-sm" id="editBtn">${esc(t("edit"))}</button>` : ""}</div></div>`;
    if (!s) return `${head}<div class="panel-body"><div class="notice">${esc(status === "not_relevant" ? t("summaryNotRelevant") : t("noSummary"))}</div></div>`;
    const text = sl === "fr" ? s.short_description_fr : s.short_description_de;
    return `${head}<div class="panel-body">
      <div class="summary-text">${esc(text || "–")}</div>
      <div class="summary-meta">
        <span>${esc(t("author"))}: <b>${esc(s.author || "–")}</b></span>
        <span>${esc(t("updated"))}: ${fmtDateTime(s.updated_at)}</span>
        ${s.summary_block ? `<span class="lock">🔒 ${esc(t("locked"))}</span>` : `<span>🤖 ${esc(t("whoAi"))}</span>`}
      </div></div>`;
  }

  // ----- right: chat -----
  function mdLite(text) {
    const lines = esc(text).split("\n");
    let html = "", inList = false;
    for (const raw of lines) {
      const line = raw.replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/`([^`]+)`/g, "<code>$1</code>");
      const li = line.match(/^\s*(?:[-*•]|\d+\.)\s+(.*)/);
      if (li) { if (!inList) { html += "<ul>"; inList = true; } html += `<li>${li[1]}</li>`; continue; }
      if (inList) { html += "</ul>"; inList = false; }
      if (line.trim()) html += `<p>${line}</p>`;
    }
    return html + (inList ? "</ul>" : "");
  }
  function chatHtml(d) {
    const msgs = state.chats[d.decision_id] || [];
    const configured = state.meta?.apertus?.configured;
    const log = msgs.length
      ? msgs.map((m) => `<div class="msg ${m.role}">${m.pending ? `<span class="typing"><i></i><i></i><i></i></span>` : mdLite(m.content)}
          ${(m.actions || []).length ? `<div class="acts">${m.actions.map((a) => `<span class="pill ${a.ok ? "pill-teal" : "pill-orange"}">${esc(a.tool)} ${esc(t("toolRan"))}</span>`).join("")}</div>` : ""}</div>`).join("")
      : `<div class="msg system">${esc(configured ? t("chatHello") : t("chatNotConfigured"))}</div>`;
    return `<div class="panel-head"><div><p class="eyebrow">${esc(t("assistant"))}</p><div class="small muted">${esc(t("assistantSub"))}${configured ? ` · ${esc(state.meta.apertus.model)}` : ""}</div></div>
        <span class="pill ${configured ? "pill-teal" : "pill-grey"}">${esc(configured ? t("connected") : t("notConnected"))}</span></div>
      <div class="chat">
        <div class="chat-log">${log}</div>
        ${msgs.length || !configured ? "" : `<div class="suggest">${["sug1", "sug2", "sug3"].map((k) => `<button class="chip" data-sug="${k}">${esc(t(k))}</button>`).join("")}</div>`}
        <form class="chat-input" id="chatForm"><textarea id="chatIn" placeholder="${esc(t("chatPh"))}"></textarea><button class="btn btn-primary" type="submit">${esc(t("send"))}</button></form>
      </div>`;
  }

  async function sendChat(d, text) {
    text = text.trim();
    if (!text) return;
    const id = d.decision_id;
    const msgs = (state.chats[id] = state.chats[id] || []);
    msgs.push({ role: "user", content: text });
    msgs.push({ role: "assistant", pending: true, content: "" });
    redrawPanel("chatPanel", chatHtml(d), d);
    try {
      const res = await api("/api/chat", { method: "POST", body: {
        messages: msgs.filter((m) => !m.pending && m.role !== "system").map((m) => ({ role: m.role, content: m.content })),
        decision_id: id, lang: state.lang } });
      msgs.pop();
      if (res.error === "not_configured") msgs.push({ role: "system", content: t("chatNotConfigured") });
      else if (res.error && !res.reply) msgs.push({ role: "system", content: "⚠ " + res.error });
      else msgs.push({ role: "assistant", content: res.reply || "…", actions: res.actions || [] });
      if ((res.actions || []).some((a) => a.write && a.ok)) pollJob();
    } catch (e) {
      msgs.pop();
      msgs.push({ role: "system", content: "⚠ " + e.message });
    }
    if (state.active === id && state.view === "decision") redrawPanel("chatPanel", chatHtml(d), d);
  }

  function redrawPanel(panelId, html, d) {
    const el = document.getElementById(panelId);
    if (!el) return;
    el.innerHTML = html;
    bindDecision(d, panelId);
    const log = $(".chat-log"); if (log && panelId === "chatPanel") log.scrollTop = log.scrollHeight;
  }

  function bindDecision(d, only) {
    const scope = only ? document.getElementById(only) : document;
    if (!only) {
      document.querySelectorAll("[data-cite]").forEach((b) => b.addEventListener("click", () => openTab(b.dataset.cite, b.dataset.cdocket, true)));
    }
    scope.querySelector("#relBtn")?.addEventListener("click", () => relevanceModal(d));
    scope.querySelector("#triageBtn")?.addEventListener("click", async (e) => {
      const btn = e.currentTarget;
      btn.disabled = true;
      btn.textContent = t("triageRunning");
      try {
        await api(`/api/decisions/${encodeURIComponent(d.decision_id)}/triage`, { method: "POST", body: {} });
        toast(t("triageDone"));
        await refreshDecision(d.decision_id);
      } catch (err) {
        toast(err.message, "error");
        btn.disabled = false;
        btn.textContent = t("runOneTriage");
      }
    });
    scope.querySelector("#editBtn")?.addEventListener("click", () => summaryModal(d));
    scope.querySelector("#genBtn")?.addEventListener("click", () => formModal(d));
    scope.querySelector("#delBtn")?.addEventListener("click", async (e) => {
      if (!window.confirm(t("confirmDeleteSummary"))) return;
      const btn = e.currentTarget;
      btn.disabled = true;
      try {
        await api(`/api/decisions/${encodeURIComponent(d.decision_id)}/summary`, { method: "DELETE" });
        toast(t("sum_removed"));
        await refreshDecision(d.decision_id);
      } catch (err) { toast(err.message, "error"); btn.disabled = false; }
    });
    scope.querySelectorAll("[data-slang]").forEach((b) => b.addEventListener("click", () => {
      state.summaryLang[d.decision_id] = b.dataset.slang;
      redrawPanel("sumPanel", summaryHtml(d), d);
    }));
    scope.querySelectorAll("[data-sug]").forEach((b) => b.addEventListener("click", () => sendChat(d, t(b.dataset.sug))));
    const form = scope.querySelector("#chatForm");
    if (form) {
      const input = scope.querySelector("#chatIn");
      form.addEventListener("submit", (e) => { e.preventDefault(); const v = input.value; input.value = ""; sendChat(d, v); });
      input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); } });
    }
  }

  async function refreshDecision(id) {
    await getDetail(id, true);
    state.stats = null;
    refreshMeta();
    if (state.view === "decision" && state.active === id) renderDecisionView();
  }

  // ----- modals -----
  function modal({ title, intro, body, wide, compact, saveLabel, onSave }) {
    const root = $("#modalRoot");
    root.innerHTML = `<div class="modal-backdrop"><div class="modal ${wide ? "modal-wide" : ""} ${compact ? "modal-compact" : ""}" role="dialog" aria-modal="true">
      <div class="modal-head"><h2>${esc(title)}</h2>${intro ? `<p class="muted" style="margin:6px 0 0">${esc(intro)}</p>` : ""}</div>
      <div class="modal-body">${body}</div>
      <div class="modal-foot"><button class="btn btn-ghost" data-m="cancel">${esc(t("cancel"))}</button><button class="btn btn-primary" data-m="save">${esc(saveLabel || t("save"))}</button></div>
    </div></div>`;
    const close = () => { root.innerHTML = ""; document.removeEventListener("keydown", onKey); };
    const onKey = (e) => { if (e.key === "Escape") close(); };
    document.addEventListener("keydown", onKey);
    root.querySelector('[data-m="cancel"]').addEventListener("click", close);
    root.querySelector(".modal-backdrop").addEventListener("mousedown", (e) => { if (e.target.classList.contains("modal-backdrop")) close(); });
    root.querySelector('[data-m="save"]').addEventListener("click", async (e) => {
      e.target.disabled = true;
      try { if ((await onSave(root)) !== false) close(); else e.target.disabled = false; }
      catch (err) { toast(err.message, "error"); e.target.disabled = false; }
    });
    return root;
  }

  function formModal(d) {
    const suggested = d.summary_form?.form || "C";
    let picked = state.summaryForm[d.decision_id] || suggested;
    const choice = (f) => `<button type="button" class="option ${picked === f ? "selected" : ""}" data-form="${f}"><span><b>${esc(t("form" + f))}</b>${f === suggested ? `<span class="muted small">${esc(t("formSuggested"))}</span>` : ""}</span></button>`;
    const root = modal({
      title: t("formPick"), intro: d.summary_form?.reason || t("formPickIntro"), compact: true, saveLabel: t("generate"),
      body: `<div class="form-choices">${["A", "B", "C"].map(choice).join("")}</div>`,
      onSave: () => {
        state.summaryForm[d.decision_id] = picked;
        const btn = document.querySelector("#genBtn");
        if (btn) { btn.disabled = true; btn.textContent = t("generating"); }
        toast(t("sumWorking"), "ok", 8000);
        api(`/api/decisions/${encodeURIComponent(d.decision_id)}/summary/generate`, { method: "POST", body: { force: true, form: picked } })
          .then(async (r) => {
            toast(t("sum_" + r.status), r.status === "created" ? "ok" : "error");
            await refreshDecision(d.decision_id);
          })
          .catch((err) => {
            toast(err.message, "error");
            const again = document.querySelector("#genBtn");
            if (again) { again.disabled = false; again.textContent = t("generate"); }
          });
      },
    });
    root.querySelectorAll("[data-form]").forEach((b) => b.addEventListener("click", () => {
      picked = b.dataset.form;
      root.querySelectorAll("[data-form]").forEach((x) => x.classList.toggle("selected", x.dataset.form === picked));
    }));
  }

  function relevanceModal(d) {
    const current = d.triage?.relevance_decision === "relevant";
    const root = modal({
      title: t("mRelTitle") + " · " + d.docket_number, intro: t("mRelIntro"),
      body: `
        <label class="option ${current ? "" : "selected"}"><input type="radio" name="rel" value="0" ${current ? "" : "checked"}><span><b>${esc(t("optNot"))}</b><span class="muted small">${esc(t("optNotDesc"))}</span></span></label>
        <label class="option ${current ? "selected" : ""}"><input type="radio" name="rel" value="1" ${current ? "checked" : ""}><span><b>${esc(t("optRelevant"))}</b><span class="muted small">${esc(t("optRelevantDesc"))}</span></span></label>
        <div class="field"><label>${esc(t("comment"))}</label><textarea class="area" id="relComment" placeholder="${esc(t("commentPh"))}" style="min-height:70px">${esc(d.triage?.manual_comment || "")}</textarea></div>
        <div class="small muted">👤 ${esc(state.user)}</div>`,
      onSave: async (r) => {
        const relevant = r.querySelector('input[name="rel"]:checked').value === "1";
        const res = await api(`/api/decisions/${encodeURIComponent(d.decision_id)}/relevance`, { method: "POST",
          body: { relevant, comment: r.querySelector("#relComment").value } });
        toast(t("tRelSaved") + " " + t("sum_" + res.summary.status), res.summary.status === "engine_unavailable" ? "warn" : "ok", 7000);
        await refreshDecision(d.decision_id);
      },
    });
    root.querySelectorAll(".option").forEach((o) => o.addEventListener("change", () => {
      root.querySelectorAll(".option").forEach((x) => x.classList.toggle("selected", x.querySelector("input").checked));
    }));
  }

  function summaryModal(d) {
    const s = (d.summaries || [])[0] || {};
    modal({
      title: t("mSumTitle") + " · " + d.docket_number, intro: t("mSumIntro", { user: state.user }), wide: true,
      body: `<div class="two-col">
        <div class="field"><label>${esc(t("german"))}</label><textarea class="area" id="sumDe" style="min-height:260px">${esc(s.short_description_de || "")}</textarea></div>
        <div class="field"><label>${esc(t("french"))}</label><textarea class="area" id="sumFr" style="min-height:260px">${esc(s.short_description_fr || "")}</textarea></div></div>`,
      onSave: async (r) => {
        const de = r.querySelector("#sumDe").value.trim(), fr = r.querySelector("#sumFr").value.trim();
        if (!de || !fr) { toast(t("bothRequired"), "error"); return false; }
        await api(`/api/decisions/${encodeURIComponent(d.decision_id)}/summary`, { method: "PUT", body: { de, fr } });
        toast(t("tSumSaved"));
        await refreshDecision(d.decision_id);
      },
    });
  }

  // =====================================================================
  // SETTINGS
  // =====================================================================
  async function renderSettings() {
    const app = $("#app");
    try { state.settings = await api("/api/settings"); } catch (e) { app.innerHTML = `<div class="page"><div class="card card-pad">${esc(e.message)}</div></div>`; return; }
    if (state.view !== "settings") return;
    const s = state.settings;
    const cfg = s.triage.config || { active: "", versions: [] };
    const versions = cfg.versions || [];
    const shownId = state.triageShown || cfg.active;
    const shown = versions.find((v) => v.id === shownId) || versions[versions.length - 1] || { id: "", model: "8b", prompt: "", rules: [] };
    const scopes = [["parties", t("scopeParties")], ["subject", t("scopeSubject")], ["considerations", t("scopeConsiderations")], ["disposition", t("scopeDisposition")], ["full_text", t("scopeFull")]];
    const ruleCard = (rule) => `<article class="trule" draggable="true" data-group="${esc(rule.group)}">
      <div class="trule-top"><span class="drag" title="${esc(t("dragRule"))}">↕</span>
        <label class="check"><input class="rule-active" type="checkbox" ${rule.active ? "checked" : ""}> ${esc(t("ruleActive"))}</label>
        <button type="button" class="btn btn-sm rule-copy">${esc(t("ruleCopy"))}</button>
        <button type="button" class="btn btn-sm rule-del">${esc(t("ruleDelete"))}</button></div>
      <input class="input rule-title" value="${esc(rule.title || "")}" placeholder="${esc(t("ruleTitle"))}">
      <input class="input rule-desc" value="${esc(rule.description || "")}" placeholder="${esc(t("ruleDesc"))}">
      <input class="input rule-reason" value="${esc(rule.reason || "")}" placeholder="${esc(t("ruleReason"))}">
      <select class="input rule-scope">${scopes.map(([id, label]) => `<option value="${id}" ${rule.scope === id ? "selected" : ""}>${esc(label)}</option>`).join("")}</select>
      <textarea class="area rule-terms" placeholder="${esc(t("ruleTerms"))}">${esc((rule.terms || []).join("\n"))}</textarea>
    </article>`;
    const groupHtml = (group) => `<div class="rule-col"><div class="row-gap"><h3>${group === "R" ? esc(t("groupR")) : esc(t("groupK"))}</h3>
      <button type="button" class="btn btn-sm" data-add="${group}">${esc(group === "R" ? t("ruleAddR") : t("ruleAddK"))}</button></div>
      <div class="rule-list" id="rules-${group}" data-group="${group}">${(shown.rules || []).filter((r) => r.group === group).map(ruleCard).join("")}</div></div>`;
    app.innerHTML = `<div class="page" style="max-width:1100px">
      <div class="card card-pad"><p class="eyebrow">${esc(t("userTitle"))}</p><h2>${esc(t("userTitle"))}</h2>
        <p class="muted">${esc(t("userDesc"))}</p>
        <form class="row-gap" id="userForm"><input class="input grow" id="userIn" value="${esc(state.user)}" maxlength="80" aria-label="${esc(t("userName"))}"><button class="btn btn-primary" type="submit">${esc(t("save"))}</button></form></div>
      <div><p class="eyebrow">${esc(t("navSettings"))}</p><h1 style="font-size:28px">${esc(t("settingsTitle"))}</h1><p class="muted" style="margin:4px 0 0">${esc(t("settingsSub"))}</p></div>
      <div class="card card-pad wide-card" id="triageEditor">
        <p class="eyebrow">${esc(t("cfgTriage"))}</p><h2>${esc(t("cfgTriage"))}</h2>
        <p class="muted">${esc(t("triageEditorHelp"))}</p>
        <div class="row-gap" style="margin:12px 0">
          <label>${esc(t("version"))} <select class="input" id="triageVersion">${versions.map((v) => `<option value="${esc(v.id)}" ${v.id === shown.id ? "selected" : ""}>${esc(t("version"))} ${esc(v.id)}</option>`).join("")}</select></label>
          <button type="button" class="btn btn-sm" id="activateVersion">${esc(t("activateVersion"))}</button>
          <span class="pill pill-teal">${esc(t("activeVersion"))}: ${esc(cfg.active || "–")}</span>
        </div>
        <div class="row-gap" id="triageModel">${["8b", "70b"].map((id) => `<label class="option ${shown.model === id ? "selected" : ""}"><input type="radio" name="triageModel" value="${id}" ${shown.model === id ? "checked" : ""}><span><b>${id.toUpperCase()}</b></span></label>`).join("")}</div>
        <label class="field-label">${esc(t("prompt"))}</label>
        <textarea class="area" id="triagePrompt">${esc(shown.prompt || "")}</textarea>
        <div class="two-col" style="margin-top:14px">${groupHtml("R")}${groupHtml("K")}</div>
        <div class="row-gap" style="margin-top:14px"><button type="button" class="btn btn-primary" id="saveTriage">${esc(t("saveVersion"))}</button></div>
      </div></div>`;
    $("#userForm").addEventListener("submit", (e) => {
      e.preventDefault();
      const v = $("#userIn").value.trim();
      if (!v) return;
      state.user = v; store.set("user", v); applyStaticTexts();
      toast(t("userSaved", { name: v }));
    });
    const editor = $("#triageEditor");
    let dragEl = null;
    const clearDropLine = () => editor.querySelectorAll(".drop-line").forEach((el) => el.remove());
    const placeDropLine = (list, before) => {
      const line = editor.querySelector(".drop-line") || document.createElement("div");
      line.className = "drop-line";
      if (before && before.parentElement === list) list.insertBefore(line, before);
      else list.appendChild(line);
    };
    editor.addEventListener("dragstart", (e) => {
      const el = e.target.closest(".trule");
      if (!el) return;
      dragEl = el;
      el.classList.add("dragging");
    });
    editor.addEventListener("dragend", () => { clearDropLine(); dragEl?.classList.remove("dragging"); dragEl = null; });
    editor.addEventListener("dragover", (e) => {
      const list = e.target.closest(".rule-list");
      if (!list || !dragEl) return;
      e.preventDefault();
      if (e.target.classList.contains("drop-line")) return;
      const over = e.target.closest(".trule");
      if (over && over !== dragEl && list.contains(over)) {
        const rect = over.getBoundingClientRect();
        const after = e.clientY > rect.top + rect.height / 2;
        placeDropLine(list, after ? over.nextElementSibling : over);
      } else placeDropLine(list, null);
    });
    editor.addEventListener("drop", (e) => {
      const list = e.target.closest(".rule-list");
      if (!list || !dragEl) return;
      e.preventDefault();
      const line = list.querySelector(".drop-line");
      if (line) list.insertBefore(dragEl, line);
      else list.appendChild(dragEl);
      clearDropLine();
    });
    editor.addEventListener("click", (e) => {
      if (e.target.classList.contains("rule-del")) { e.target.closest(".trule")?.remove(); return; }
      if (e.target.classList.contains("rule-copy")) {
        const el = e.target.closest(".trule");
        const group = el.closest(".rule-list")?.dataset.group || el.dataset.group;
        const wrap = document.createElement("div");
        wrap.innerHTML = ruleCard({
          group,
          active: el.querySelector(".rule-active").checked,
          title: el.querySelector(".rule-title").value,
          description: el.querySelector(".rule-desc").value,
          reason: el.querySelector(".rule-reason").value,
          scope: el.querySelector(".rule-scope").value,
          terms: el.querySelector(".rule-terms").value.split(/\n/).map((line) => line.trim()).filter(Boolean),
        });
        el.after(wrap.firstElementChild);
        return;
      }
      const add = e.target.closest("[data-add]");
      if (!add) return;
      const group = add.dataset.add;
      const wrap = document.createElement("div");
      wrap.innerHTML = ruleCard({ group, active: true, title: "", description: "", reason: "", scope: group === "R" ? "parties" : "full_text", terms: [] });
      document.getElementById("rules-" + group).appendChild(wrap.firstElementChild);
    });
    const readRules = (group) => [...document.querySelectorAll(`#rules-${group} .trule`)].map((el) => ({
      group,
      active: el.querySelector(".rule-active").checked,
      title: el.querySelector(".rule-title").value.trim(),
      description: el.querySelector(".rule-desc").value.trim(),
      reason: el.querySelector(".rule-reason").value.trim(),
      scope: el.querySelector(".rule-scope").value,
      terms: el.querySelector(".rule-terms").value.split(/\n/).map((line) => line.trim()).filter(Boolean),
    }));
    $("#triageVersion").addEventListener("change", (e) => { state.triageShown = e.target.value; renderSettings(); });
    $("#activateVersion").addEventListener("click", async () => {
      try {
        const config = await api("/api/settings/triage/activate", { method: "POST", body: { id: $("#triageVersion").value } });
        state.settings.triage.config = config;
        state.triageShown = config.active;
        toast(t("versionActivated", { id: config.active }));
        renderSettings();
      } catch (err) { toast(err.message, "error"); }
    });
    $("#saveTriage").addEventListener("click", async () => {
      const model = document.querySelector("input[name=triageModel]:checked")?.value || "8b";
      try {
        const config = await api("/api/settings/triage", { method: "POST", body: {
          model, prompt: $("#triagePrompt").value, rules: [...readRules("R"), ...readRules("K")],
        } });
        state.settings.triage.config = config;
        state.triageShown = config.active;
        toast(t("versionSaved", { id: config.active }));
        renderSettings();
      } catch (err) { toast(err.message, "error"); }
    });
    document.querySelectorAll("#triageModel input").forEach((input) => input.addEventListener("change", () => {
      document.querySelectorAll("#triageModel .option").forEach((el) => {
        el.classList.toggle("selected", el.querySelector("input").checked);
      });
    }));
  }

  // =====================================================================
  // JOBS (sync / triage / summaries)
  // =====================================================================
  async function startJob(kind) {
    try {
      const job = await api("/api/jobs/" + kind, { method: "POST", body: kind === "sync" ? { n: 5 } : {} });
      if (kind === "sync") toast(t("tSyncStarted"));
      state.job = job; showJob(); pollJob();
    } catch (e) { toast(e.status === 409 ? t("tBusy") : e.message, "error"); }
  }
  function jobLabel(job) {
    const name = { sync: t("jobSync"), triage: t("jobTriage"), summaries: t("jobSummaries") }[job.kind] || job.kind;
    const step = job.step?.startsWith("Triage") ? t("jobTriage") : job.step?.startsWith("Summary") ? t("jobSummaries") : job.step?.startsWith("Import") ? "Import" : "";
    return `${name}${step && step !== name ? " · " + step : ""}${job.total ? ` ${job.done}/${job.total}` : ""}…`;
  }
  function showJob() {
    const running = state.job && state.job.state === "running";
    $("#jobPill").classList.toggle("hidden", !running);
    $("#syncBtn").disabled = !!running;
    if (running) $("#jobText").textContent = jobLabel(state.job);
  }
  function pollJob() {
    clearTimeout(state.pollTimer);
    state.pollTimer = setTimeout(async () => {
      try {
        const { job } = await api("/api/jobs/current");
        const wasRunning = state.job?.state === "running";
        state.job = job; showJob();
        if (job && job.state === "running") return pollJob();
        if (job && wasRunning) jobFinished(job);
      } catch { pollJob(); }
    }, 1200);
  }
  function jobFinished(job) {
    if (job.state === "error") { toast(t("tJobError", { e: job.error }), "error", 9000); }
    else {
      const r = job.result || {}, tr = r.triage, sm = r.summaries;
      const parts = [];
      if (r.sync) parts.push(t("tSyncImported", { imp: r.sync.imported ?? 0 }));
      if (tr && !tr.not_connected) parts.push(t("tAnalysed", { ana: tr.analysed ?? 0, rel: tr.relevant ?? 0, rev: tr.review ?? 0 }));
      if (sm && !sm.not_connected) parts.push(t("tSummariesCreated", { sum: sm.created ?? 0 }));
      if (parts.length) toast(parts.join(" "), "ok", 9000);
      if (tr?.not_connected) toast(t("tTriageNotConnected", { n: tr.pending ?? 0 }), "warn", 9000);
      if (sm?.not_connected && (sm.pending ?? 0) > 0) toast(t("tSummaryNotConnected", { n: sm.pending }), "warn", 9000);
    }
    state.details = {};
    refreshMeta().then(() => {
      // keep a preset range ("30 days", "all") anchored to the newest decision
      const f = state.filters;
      if (f && f.preset !== null && f.preset !== undefined && state.meta?.last_date) {
        const last = state.meta.last_date;
        Object.assign(f, f.preset ? { from: addDays(last, -(f.preset - 1)), to: last } : { from: state.meta.first_date, to: last });
      }
      state.stats = null; render();
    });
  }

  async function refreshMeta() {
    try { state.meta = await api("/api/meta"); } catch { /* keep old */ }
    return state.meta;
  }

  // =====================================================================
  // init
  // =====================================================================
  document.addEventListener("click", (e) => {
    const nav = e.target.closest("[data-nav]");
    if (nav && !e.target.closest(".langswitch")) {
      const v = nav.dataset.nav;
      go(v === "decision" ? "decision" : v, v === "decision" ? state.active : null);
    }
  });
  document.querySelectorAll(".langswitch button").forEach((b) => b.addEventListener("click", () => {
    state.lang = b.dataset.lang; store.set("lang", state.lang); render();
  }));
  $("#syncBtn").addEventListener("click", () => startJob("sync"));
  window.addEventListener("hashchange", route);

  (async function init() {
    applyStaticTexts();
    await refreshMeta();
    if (state.meta?.job?.state === "running") { state.job = state.meta.job; showJob(); pollJob(); }
    route();
  })();
})();
