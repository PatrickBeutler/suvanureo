const state = {
  filename: "",
  sourceText: "",
  prepared: null,
  selected: new Set(),
  originalDe: "",
  originalFr: "",
};

const $ = (id) => document.getElementById(id);

const FINDING_LABELS = {
  EMPTY_OUTPUT: "Text fehlt oder ist zu kurz",
  MISSING_UNIT: "Inhalt aus der Auswahl fehlt im Text",
  MISSING_QUALIFIER: "Voraussetzung oder Ausnahme fehlt",
  UNGROUNDED_NUMBER: "Zahl kommt so nicht im Original vor",
  UNGROUNDED_PROVISION: "Norm kommt so nicht im Original vor",
  CROSS_LINGUAL_GAP: "DE und FR decken den Inhalt nicht gleich ab",
  INVALID_MODEL_JSON: "Modellantwort war formal ungültig",
  ROLE_MISMATCH: "Parteivorbringen wirkt wie Gerichtsfeststellung",
  OPEN_QUESTION_AS_DECIDED: "Offene Frage wirkt entschieden",
};

function formatError(data, fallback) {
  const d = data && data.detail;
  if (typeof d === "string") return d;
  if (Array.isArray(d)) return d.map((x) => x.msg || JSON.stringify(x)).join("; ");
  return fallback;
}

function setNext(text) {
  $("nextText").textContent = text;
}

function setStatus(msg, busy = false) {
  $("status").textContent = msg || "";
  $("btnPrepare").disabled = busy;
  if (busy) {
    $("btnBoth").disabled = true;
  } else if (state.prepared) {
    setWriteEnabled(true);
  }
}

function setWriteEnabled(on) {
  $("btnBoth").disabled = !on;
}

function kindLabel(kind) {
  return (
    {
      fact: "Sachverhalt",
      legal_rule: "Rechtsaussage",
      outcome: "Ausgang",
      other: "Stelle",
    }[kind] || "Stelle"
  );
}

function unitSnippet(unit) {
  const quote = (unit.source_refs[0] && unit.source_refs[0].quote) || unit.text || "";
  return quote.replace(/\s+/g, " ").trim().slice(0, 220);
}

function updateMeta() {
  const n = (state.sourceText || "").trim().length;
  $("fileMeta").textContent = n
    ? `${state.filename ? state.filename + " · " : ""}${n.toLocaleString("de-CH")} Zeichen`
    : "Noch kein Text";
}

async function init() {
  try {
    const h = await fetch("/api/health").then((r) => r.json());
    $("health").textContent = `${h.pipeline_version || "v9"} · ${h.model || ""}`;
  } catch {
    $("health").textContent = "API offline";
  }
  $("fileInput").addEventListener("change", onFile);
  $("sourceInput").addEventListener("input", () => {
    state.sourceText = $("sourceInput").value;
    updateMeta();
    if ((state.sourceText || "").trim().length > 40) {
      setNext("«1. Stellen vorschlagen» klicken.");
    }
  });
  $("btnPrepare").addEventListener("click", onPrepare);
  $("btnBoth").addEventListener("click", () => onGenerate(["de", "fr"]));
  setWriteEnabled(false);
  setNext("Links Urteil laden.");
}

async function onFile(ev) {
  const file = ev.target.files && ev.target.files[0];
  if (!file) return;
  state.filename = file.name;
  state.sourceText = await file.text();
  $("sourceInput").value = state.sourceText;
  updateMeta();
  setNext("«1. Stellen vorschlagen» klicken.");
  setStatus("Urteil geladen.");
}

function manifestFromSelection() {
  const prepared = state.prepared;
  const manifest = structuredClone(prepared.manifest);
  const units = prepared.units;
  const byId = Object.fromEntries(units.map((u) => [u.unit_id, u]));
  manifest.selected_units = [...state.selected].map((id) => {
    const existing = (prepared.manifest.selected_units || []).find((s) => s.unit_id === id);
    if (existing) return existing;
    const unit = byId[id];
    return {
      unit_id: id,
      source_refs: unit.source_refs,
      kind: unit.kind,
      required: true,
      related_unit_ids: [],
      qualifier_refs: unit.qualifier_refs || [],
      facts: unit.facts || [],
      reason: "manuell hinzugefügt",
    };
  });
  manifest.omitted_unit_ids = units.map((u) => u.unit_id).filter((id) => !state.selected.has(id));
  return manifest;
}

function makeUnitRow(unit) {
  const row = document.createElement("label");
  row.className = "toggle-row";
  const box = document.createElement("input");
  box.type = "checkbox";
  box.checked = state.selected.has(unit.unit_id);
  box.addEventListener("change", () => {
    if (box.checked) state.selected.add(unit.unit_id);
    else state.selected.delete(unit.unit_id);
    renderSelection();
    setNext("Auswahl passt? Dann «2. DE und FR schreiben».");
    setStatus(`${state.selected.size} Stellen gewählt.`);
  });
  const text = document.createElement("div");
  text.className = "toggle-label";
  text.innerHTML = `<strong>${kindLabel(unit.kind)}</strong><br>${unitSnippet(unit)}`;
  row.append(box, text);
  return row;
}

function renderSelection() {
  const prepared = state.prepared;
  if (!prepared) return;
  $("caseLine").textContent = `${prepared.docket || prepared.export_id || "Urteil"} · ${
    prepared.source_language === "fr" ? "französisches Original" : "deutsches Original"
  }`;
  $("selectionSummary").textContent = prepared.manifest.ui_theme
    ? prepared.manifest.ui_theme
    : `${state.selected.size} Stellen gewählt. Häkchen setzen oder unter «Weitere Stellen» ergänzen.`;

  const chosen = $("unitsChosen");
  const other = $("unitsOther");
  chosen.innerHTML = "";
  other.innerHTML = "";
  prepared.units.forEach((unit) => {
    const row = makeUnitRow(unit);
    if (state.selected.has(unit.unit_id)) chosen.appendChild(row);
    else other.appendChild(row);
  });
  if (!chosen.children.length) {
    chosen.textContent = "Noch nichts gewählt.";
  }

  const refs = $("refs");
  refs.innerHTML = "";
  (prepared.retrieval || []).forEach((hit) => {
    const p = document.createElement("p");
    const label = (hit.export_id || "").replace(/^Export_/, "").replace(/_/g, " ");
    p.textContent = `${label} — ${(hit.reasons || []).slice(0, 2).join("; ") || "ähnlich"}`;
    refs.appendChild(p);
  });
  if (!prepared.retrieval || !prepared.retrieval.length) {
    refs.textContent = "Keine vergleichbaren Fälle gefunden. Das Schreiben geht trotzdem.";
  }
}

function friendlyFinding(f) {
  const label = FINDING_LABELS[f.error_code] || f.error_code;
  const lang =
    f.target_language === "de" ? "DE" : f.target_language === "fr" ? "FR" : "DE/FR";
  const detail = (f.detail || "").replace(/\s+/g, " ").trim().slice(0, 120);
  return `${lang}: ${label}${detail ? " — " + detail : ""}`;
}

function showAutoFix(data) {
  const findings = data.findings || [];
  const major = findings.filter((f) => f.severity === "major");
  const fixed = data.auto_corrected || [];
  $("checkCard").hidden = false;
  const summary = $("fixSummary");
  const details = $("findingsDetails");
  const root = $("findings");
  root.innerHTML = "";

  if (fixed.length && !major.length) {
    summary.textContent =
      "Automatisch nachkorrigiert (" +
      fixed.map((x) => x.toUpperCase()).join(", ") +
      "). Texte rechts sind die korrigierte Fassung.";
    details.hidden = true;
    return;
  }
  if (fixed.length && major.length) {
    summary.textContent =
      "Nachkorrektur gelaufen. Es bleiben " +
      major.length +
      " Punkte — ggf. erneut «2. DE und FR schreiben».";
  } else if (!major.length) {
    summary.textContent = "Keine automatische Korrektur nötig.";
    details.hidden = true;
    return;
  } else {
    summary.textContent =
      "Automatische Korrektur hat " +
      major.length +
      " Punkte nicht vollständig gelöst.";
  }
  details.hidden = false;
  major.slice(0, 6).forEach((f) => {
    const li = document.createElement("li");
    li.textContent = friendlyFinding(f);
    root.appendChild(li);
  });
}

async function onPrepare() {
  state.sourceText = $("sourceInput").value;
  if (state.sourceText.trim().length < 40) {
    setStatus("Bitte zuerst das Urteil einfügen oder laden.");
    setNext("Links Urteil laden.");
    return;
  }
  setNext("Mitte: Stellen werden vorgeschlagen…");
  setStatus("Bitte warten.", true);
  try {
    const res = await fetch("/api/v9/prepare", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        original_text: state.sourceText,
        filename: state.filename,
        praxisfrage: $("praxisfrage").value.trim(),
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(formatError(data, res.statusText));
    state.prepared = data;
    state.selected = new Set((data.manifest.selected_units || []).map((u) => u.unit_id));
    state.originalDe = "";
    state.originalFr = "";
    $("textDe").value = "";
    $("textFr").value = "";
    $("checkCard").hidden = true;
    renderSelection();
    setWriteEnabled(true);
    setNext("Mitte: Stellen prüfen, dann links «2. DE und FR schreiben».");
    const how =
      data.selection_mode === "llm"
        ? "Stellen vorgeschlagen."
        : "Stellen grob vorgeschlagen.";
    setStatus(`${how} ${state.selected.size} markiert.`);
  } catch (err) {
    setStatus(String(err.message || err));
    setNext("Fehler beheben, dann erneut «1. Stellen vorschlagen».");
  }
}

async function onGenerate(languages) {
  if (!state.prepared) {
    setStatus("Zuerst links «1. Stellen vorschlagen».");
    return;
  }
  if (!state.selected.size) {
    setStatus("In der Mitte mindestens eine Stelle anhaken.");
    return;
  }
  setNext("Rechts erscheinen gleich DE und FR…");
  setStatus("Schreiben läuft (ca. 10–30 s).", true);
  try {
    const res = await fetch("/api/v9/generate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        original_text: state.sourceText,
        filename: state.filename,
        praxisfrage: $("praxisfrage").value.trim(),
        manifest: manifestFromSelection(),
        languages,
        retrieval: state.prepared.retrieval || [],
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(formatError(data, res.statusText));
    if (languages.includes("de")) {
      $("textDe").value = data.text_de || "";
      state.originalDe = data.text_de || "";
    }
    if (languages.includes("fr")) {
      $("textFr").value = data.text_fr || "";
      state.originalFr = data.text_fr || "";
    }
    showAutoFix(data);
    setWriteEnabled(true);
    const frBroken = !(data.text_fr || "").trim() || (data.text_fr || "").trim().length < 80;
    const deBroken = !(data.text_de || "").trim() || (data.text_de || "").trim().length < 80;
    if (frBroken || deBroken) {
      setNext("Mindestens ein Text wirkt unvollständig — erneut «2. DE und FR schreiben».");
      setStatus("Schreiben fertig, aber unvollständig.");
    } else if ((data.auto_corrected || []).length) {
      setNext("Nachkorrektur erledigt. Texte rechts lesen.");
      setStatus(`Fertig in ${data.seconds}s · automatisch nachkorrigiert.`);
    } else {
      setNext("Texte rechts lesen.");
      setStatus(`Fertig in ${data.seconds}s.`);
    }
  } catch (err) {
    setWriteEnabled(true);
    setStatus(String(err.message || err));
    setNext("Fehler beim Schreiben. Nochmal versuchen.");
  }
}

init();
