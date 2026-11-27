const state = {
  analysis: null,
  beitragsform: "beitrag",
  toggles: {},
  gruppen: [],
  sourceText: "",
  filename: "",
  modelSource: "",
  themenanker: "",
  ziel_absatzzahl: null,
  nebenfragen_ignorieren: [],
  stilbeispiele: [],
};

const $ = (id) => document.getElementById(id);

function formatError(data, fallback) {
  if (!data) return fallback;
  const d = data.detail;
  if (typeof d === "string") return d;
  if (Array.isArray(d)) return d.map((x) => x.msg || JSON.stringify(x)).join("; ");
  if (d && typeof d === "object") return JSON.stringify(d);
  return fallback;
}

async function init() {
  try {
    const h = await fetch("/api/health").then((r) => r.json());
    $("health").textContent = `Config v${h.schema_version} · ${h.model || "model?"}`;
  } catch {
    $("health").textContent = "API offline";
  }

  await loadRules({ silent: true });
  updateSuggestPlaceholders();

  $("fileInput").addEventListener("change", onLocalFile);
  $("sourceInput").addEventListener("input", () => {
    state.sourceText = $("sourceInput").value;
    updateFileMeta();
  });
  $("btnAnalyze").addEventListener("click", onAnalyze);
  $("btnGenerate").addEventListener("click", onGenerate);
}

function updateSuggestPlaceholders() {
  if (state.analysis) return;
  $("suggestForm").textContent = "Suva-Beitrag";
  $("suggestAnchor").textContent = "Noch kein Anker.";
  $("suggestReason").textContent = "Noch keine Einordnung.";
  renderSelection([], [], null);
}

function renderSelection(gewaehlt, weggelassen, meta) {
  const chosen = $("selectChosen");
  const omitted = $("selectOmitted");
  const metaEl = $("selectMeta");
  chosen.innerHTML = "";
  omitted.innerHTML = "";

  const items = Array.isArray(gewaehlt) ? gewaehlt : [];
  if (!items.length) {
    const li = document.createElement("li");
    li.className = "muted-item";
    li.textContent = "Noch keine Selektion.";
    chosen.appendChild(li);
  } else {
    items.forEach((g) => {
      const li = document.createElement("li");
      const aussage = (g && (g.aussage || g.thema)) || "";
      li.textContent = aussage || JSON.stringify(g);
      const fund = (g && g.fundstelle) || "";
      if (fund) {
        const span = document.createElement("span");
        span.className = "fund";
        span.textContent = fund;
        li.appendChild(span);
      }
      chosen.appendChild(li);
    });
  }

  const omit = Array.isArray(weggelassen) ? weggelassen : [];
  if (!omit.length) {
    const li = document.createElement("li");
    li.className = "muted-item";
    li.textContent = "—";
    omitted.appendChild(li);
  } else {
    omit.forEach((w) => {
      const li = document.createElement("li");
      const thema = (w && (w.thema || w.aussage)) || "";
      const warum = (w && w.warum) || "";
      li.textContent = warum ? `${thema} — ${warum}` : thema || JSON.stringify(w);
      omitted.appendChild(li);
    });
  }

  if (!meta) {
    metaEl.textContent = "";
    return;
  }
  const bits = [];
  if (meta.ziel_absatzzahl) bits.push(`${meta.ziel_absatzzahl} Absätze geplant`);
  if (meta.selektion_modus) bits.push(meta.selektion_modus);
  if (meta.rag_n) bits.push(`${meta.rag_n} Stilbeispiele`);
  metaEl.textContent = bits.join(" · ");
}

async function loadRules({ silent = false } = {}) {
  if (!silent) setStatus("Lade Schreibregeln…", true);
  try {
    const res = await fetch(`/api/forms/beitrag`);
    const data = await res.json();
    if (!res.ok) throw new Error(formatError(data, res.statusText));
    state.beitragsform = "beitrag";
    state.toggles = { ...data.toggles };
    state.gruppen = data.gruppen || [];
    renderGroups();
    if (!state.analysis) {
      $("suggestForm").textContent = data.beitragsform_label || "Suva-Beitrag";
    }
    if (!silent) setStatus("Schreibregeln geladen.");
  } catch (err) {
    setStatus(String(err.message || err));
  }
}

async function onLocalFile(ev) {
  const file = ev.target.files && ev.target.files[0];
  if (!file) return;
  setStatus(`Lese ${file.name}…`, true);
  try {
    const text = await file.text();
    state.sourceText = text;
    state.filename = file.name;
    $("sourceInput").value = text;
    updateFileMeta();
    setStatus(`Geladen: ${file.name}`);
  } catch (err) {
    setStatus(String(err.message || err));
  }
}

function updateFileMeta() {
  const n = (state.sourceText || "").trim().length;
  $("fileMeta").textContent = n
    ? `${state.filename ? state.filename + " · " : ""}${n.toLocaleString("de-CH")} Zeichen`
    : "Noch kein Text.";
}

function setStatus(msg, busy = false) {
  $("status").textContent = msg || "";
  $("btnAnalyze").disabled = busy;
  $("btnGenerate").disabled = busy;
}

function ensureSource() {
  state.sourceText = $("sourceInput").value;
  if (!state.sourceText || state.sourceText.trim().length < 40) {
    throw new Error("Bitte den Originalurteil-Text einfügen.");
  }
}

async function onAnalyze() {
  try {
    ensureSource();
  } catch (err) {
    setStatus(String(err.message || err));
    return;
  }

  setStatus("Apertus wählt Inhalt…", true);
  try {
    const res = await fetch("/api/analyze", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        original_text: state.sourceText,
        filename: state.filename,
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(formatError(data, res.statusText));

    state.analysis = data;
    state.beitragsform = "beitrag";
    state.toggles = { ...data.toggles };
    state.gruppen = data.gruppen || [];
    state.modelSource = data.source_text || state.sourceText;
    state.themenanker = data.themenanker || data.topic || "";
    state.ziel_absatzzahl = data.ziel_absatzzahl || null;
    state.nebenfragen_ignorieren = data.nebenfragen_ignorieren || [];
    state.stilbeispiele = data.stilbeispiele || data.rag_examples || [];

    $("caseLine").textContent = `${data.case_id || state.filename || "Urteil"} · ${data.topic || data.title}`;
    const n = data.ziel_absatzzahl || (data.gewaehlt || []).length || "—";
    $("suggestForm").textContent = `${data.beitragsform_label || "Suva-Beitrag"} · ${n} Abs.`;
    $("suggestAnchor").textContent = state.themenanker || "Kein Anker geliefert.";
    $("suggestReason").textContent = data.begründung
      ? data.begründung
      : "Keine Begründung geliefert.";
    if (data.unsicher) {
      $("suggestReason").textContent += " (Unsicher — Selektion prüfen.)";
    }
    renderSelection(data.gewaehlt || data.inhaltsplan || [], data.weggelassen || [], {
      ziel_absatzzahl: data.ziel_absatzzahl,
      selektion_modus: data.selektion_modus,
      rag_n: (state.stilbeispiele || []).length,
    });

    renderGroups();
    setStatus(
      data.source_truncated
        ? "Selektion fertig (Quelle gekürzt). Danach «Text erzeugen»."
        : "Selektion fertig. Danach «Text erzeugen»."
    );
  } catch (err) {
    console.error(err);
    setStatus(String(err.message || err));
  }
}

function renderGroups() {
  const root = $("groups");
  root.innerHTML = "";
  state.gruppen.forEach((g, idx) => {
    const wrap = document.createElement("div");
    wrap.className = "group" + (idx === 1 ? "" : " collapsed");

    const title = document.createElement("button");
    title.type = "button";
    title.className = "group-title";
    title.textContent = (wrap.classList.contains("collapsed") ? "▸ " : "▾ ") + g.label;
    title.addEventListener("click", () => {
      wrap.classList.toggle("collapsed");
      title.textContent =
        (wrap.classList.contains("collapsed") ? "▸ " : "▾ ") + g.label;
    });

    const body = document.createElement("div");
    body.className = "group-body";
    if (g.id === "glossar") {
      body.innerHTML =
        "<p style='color:#5b6e73;margin:8px 0'>Glossar kommt aus der Config und wird beim Formulieren mitgegeben.</p>";
    }

    (g.toggles || []).forEach((t) => {
      const row = document.createElement("div");
      row.className = "toggle-row";
      const lab = document.createElement("div");
      lab.className = "toggle-label";
      lab.textContent = t.label + (t.locked ? " (fix)" : "");
      const sw = document.createElement("label");
      sw.className = "switch";
      const input = document.createElement("input");
      input.type = "checkbox";
      input.checked = !!state.toggles[t.id];
      input.disabled = !!t.locked;
      input.addEventListener("change", () => {
        state.toggles[t.id] = input.checked;
      });
      const slider = document.createElement("span");
      slider.className = "slider";
      sw.append(input, slider);
      row.append(lab, sw);
      body.appendChild(row);
    });

    wrap.append(title, body);
    root.appendChild(wrap);
  });
}

async function onGenerate() {
  try {
    ensureSource();
  } catch (err) {
    setStatus(String(err.message || err));
    return;
  }

  setStatus("Apertus schreibt DE und FR…", true);
  $("previewDe").textContent = "Wird erzeugt…";
  $("previewFr").textContent = "En cours…";
  $("countDe").textContent = "";
  $("countFr").textContent = "";
  try {
    const res = await fetch("/api/generate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        original_text: state.modelSource || state.sourceText,
        filename: state.filename,
        beitragsform: "beitrag",
        toggles: state.toggles,
        hinweis: $("hinweis").value.trim(),
        inhaltsplan: state.analysis?.inhaltsplan || [],
        themenanker: state.themenanker || state.analysis?.themenanker || "",
        ziel_absatzzahl: state.ziel_absatzzahl || state.analysis?.ziel_absatzzahl || null,
        nebenfragen_ignorieren:
          state.nebenfragen_ignorieren || state.analysis?.nebenfragen_ignorieren || [],
        stilbeispiele: state.stilbeispiele || state.analysis?.stilbeispiele || [],
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(formatError(data, res.statusText));

    const de = data.text_de || "";
    const fr = data.text_fr || "";
    $("previewDe").textContent = de || "(leer)";
    $("previewFr").textContent = fr || "(vide)";
    const deParas = de.split(/\n\s*\n/).filter((p) => p.trim()).length;
    const frParas = fr.split(/\n\s*\n/).filter((p) => p.trim()).length;
    $("countDe").textContent = de ? `(${deParas} Abs., ${de.length} Z.)` : "";
    $("countFr").textContent = fr ? `(${frParas} Abs., ${fr.length} Z.)` : "";
    const ratio = de.length && fr.length ? fr.length / de.length : 1;
    const badge = $("parityBadge");
    if (!de || !fr) badge.textContent = "DE/FR";
    else if (Math.abs(deParas - frParas) > 0 || ratio > 1.55 || ratio < 0.65)
      badge.textContent = "Länge prüfen";
    else badge.textContent = "DE ≈ FR";

    setStatus(!de || !fr ? "Antwort ohne Text — erneut versuchen." : "Text erzeugt.");
  } catch (err) {
    console.error(err);
    $("previewDe").textContent = "Noch kein Text erzeugt.";
    $("previewFr").textContent = "Pas encore de texte.";
    setStatus(String(err.message || err));
  }
}

init();
