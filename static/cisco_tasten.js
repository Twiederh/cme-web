// Tab „Cisco-Telefone“ ohne CME: Karte „Phone-Button-Templates“ – Leitungen, BLF und Kurzwahl. Server: cisco_tasten.py.
(() => {
  const karte = document.getElementById("cisco-btn-card"), tab = document.getElementById("tab-cisco");
  if (!karte || !tab) return;
  const ART = { leitung: "Leitung", blf: "BLF-Kurzwahl", blf_holen: "BLF-Kurzwahl mit Heranholen", kurzwahl: "Kurzwahl", leer: "frei" };
  let S = null, offen = null;
  const url = (id) => `/api/cisco/tasten/${encodeURIComponent(id)}`;
  const zahl = (t, f) => t.tasten.filter(x => f(x.art)).length;

  function malen() {
    if (!S || S.ok === false) {
      karte.innerHTML = `<h2>Phone-Button-Templates</h2><div class="body">${S ? `<span class="bad-text">${esc(S.error || "Fehler beim Laden")}</span>` : "Lädt …"}</div>`;
      return;
    }
    const std = S.templates.find(t => t.standard);
    karte.innerHTML = `<h2>Phone-Button-Templates <span class="count">${S.templates.length ? `(${S.templates.length})` : ""}</span></h2>
      <div class="body"><div class="hint">Belegung der zehn Tasten neben dem Display der Cisco 88xx: Leitungen, BLF-Kurzwahlen (zeigen, ob ein Anschluss
        spricht) und Kurzwahlen. Ohne Template kommen erst die Leitungen des Telefons, dann seine Kurzwahlen aus dem Tab Telefonbuch.</div></div>
      <table><thead><tr><th>Name</th><th>Telefone</th><th>Leitungen</th><th>BLF</th><th>Kurzwahl</th><th></th></tr></thead><tbody>
      ${S.templates.map(t => `<tr><td>${esc(t.name)} ${t.standard ? badge(true, "Standard") : ""}</td>
        <td class="mono">${S.geraete.filter(g => (g.tasten || (std && std.id)) === t.id).map(g => esc(g.name)).join("<br>") || '<span class="muted">keine</span>'}</td>
        <td>${zahl(t, a => a === "leitung")}</td><td>${zahl(t, a => a.startsWith("blf"))}</td><td>${zahl(t, a => a === "kurzwahl")}</td>
        <td><div class="actions"><button class="small" data-bt-edit="${esc(t.id)}">Bearbeiten</button>
          <button class="small danger" data-bt-weg="${esc(t.id)}">Löschen</button></div></td></tr>`).join("") || `<tr><td colspan="6" class="empty">Noch kein Phone-Button-Template.</td></tr>`}
      </tbody></table>
      <div class="body" style="border-top:1px solid var(--line)"><form id="f-bt-neu"><div class="row">
        <div><label>Name</label><input name="name" required maxlength="40" placeholder="z. B. Büro"></div>
        <div><label>Ausgangspunkt</label><select name="vorlage"><option value="">Eine Leitung</option>
          ${S.templates.map(t => `<option value="${esc(t.id)}">Kopie von ${esc(t.name)}</option>`).join("")}</select></div></div>
        <div class="actions"><button class="primary" type="submit">Template anlegen</button></div><div class="msg"></div></form></div>
      <div class="body" id="bt-editor" style="border-top:1px solid var(--line)" hidden></div>`;
    if (offen) editor();
  }

  function zielHtml(t, i) {
    if (t.art.startsWith("blf")) {
      const da = S.anschluesse.some(a => a.nummer === t.number);
      return `<select data-bt-f="number" aria-label="Taste ${i + 1}: Anschluss"><option value="">Anschluss wählen …</option>
        ${t.number && !da ? `<option value="${esc(t.number)}" selected>${esc(t.number)} (gibt es nicht mehr)</option>` : ""}
        ${S.anschluesse.map(a => `<option value="${esc(a.nummer)}" ${a.nummer === t.number ? "selected" : ""}>${esc(a.nummer)} ${esc(a.name || "")}</option>`).join("")}</select>`;
    }
    if (t.art === "kurzwahl") return `<input data-bt-f="number" value="${esc(t.number || "")}" maxlength="40" placeholder="Nummer" aria-label="Taste ${i + 1}: Nummer">`;
    if (t.art === "leitung") return `<span class="muted">${offen.tasten.slice(0, i + 1).filter(x => x.art === "leitung").length}. Leitung des Telefons</span>`;
    return "";
  }

  function hinweise() {
    const n = offen.tasten.filter(t => t.art === "leitung").length;
    return S.geraete.filter(g => offen.telefone.includes(g.name) && g.leitungen !== n)
      .map(g => `<div class="hint">${esc(g.name)} hat ${g.leitungen} ${g.leitungen === 1 ? "Nummer" : "Nummern"}, das Template ${n}: ${g.leitungen < n ? "Die übrigen Leitungstasten bleiben leer." : "Die übrigen Nummern fehlen am Telefon."}
        Nummern ändern: oben „Leitungen ändern“.</div>`).join("");
  }

  function editor() {
    const ed = document.getElementById("bt-editor");
    ed.hidden = false;
    ed.innerHTML = `<form id="f-bt"><h3>Phone-Button-Template „${esc(offen.name)}“</h3>
      <div class="row"><div><label>Name</label><input name="name" required maxlength="40" value="${esc(offen.name)}"></div></div>
      <label class="check"><input type="checkbox" name="standard" ${offen.standard ? "checked" : ""}> Standard: gilt für alle Cisco 88xx ohne eigene Auswahl</label>
      <h3>Telefone</h3>
      ${S.geraete.map(g => `<label class="check"><input type="checkbox" name="telefon" value="${esc(g.name)}" ${offen.telefone.includes(g.name) ? "checked" : ""}>
        <span class="mono">${esc(g.name)}</span>&nbsp;(${esc(g.nummer)})</label>`).join("") || '<div class="muted">Noch kein Cisco 88xx angelegt.</div>'}
      <div id="bt-hinweise">${hinweise()}</div>
      <h3>Tasten</h3>
      <div class="hint">Taste 1–5 links, 6–10 rechts neben dem Display, jeweils von oben. Freie Tasten am Ende füllt die Kurzwahl des Telefons aus dem Tab Telefonbuch.
        „Mit Heranholen“: Klingelt der Anschluss, nimmt ein Druck auf die Taste den Anruf an.</div>
      <table><thead><tr><th>Taste</th><th>Art</th><th>Ziel</th><th>Beschriftung</th></tr></thead><tbody>
      ${offen.tasten.map((t, i) => `<tr data-bt-i="${i}"><td>${i + 1} <span class="muted">${i < 5 ? "links" : "rechts"}</span></td>
        <td><select data-bt-f="art" aria-label="Taste ${i + 1}: Art">${Object.keys(ART).map(a => `<option value="${a}" ${a === t.art ? "selected" : ""}>${ART[a]}</option>`).join("")}</select></td>
        <td>${zielHtml(t, i)}</td>
        <td>${t.art === "leitung" || t.art === "leer" ? "" : `<input data-bt-f="label" value="${esc(t.label || "")}" maxlength="40" placeholder="wie Nummer" aria-label="Taste ${i + 1}: Beschriftung">`}</td></tr>`).join("")}
      </tbody></table>
      <label class="check"><input type="checkbox" name="neustart" ${offen.neustart ? "checked" : ""}> Betroffene Telefone danach neu starten</label>
      <div class="actions"><button class="primary" type="submit">Speichern</button><button type="button" data-bt-zu="1">Schließen</button></div><div class="msg"></div></form>`;
  }

  function merken() {                        // Eingaben behalten, bevor der Editor neu gemalt wird
    const f = document.getElementById("f-bt");
    if (!f) return;
    Object.assign(offen, { name: f.name.value, standard: f.standard.checked, neustart: f.neustart.checked,
      telefone: [...f.querySelectorAll("[name=telefon]:checked")].map(x => x.value) });
    f.querySelectorAll("[data-bt-i]").forEach(z => z.querySelectorAll("[data-bt-f]").forEach(x => { offen.tasten[+z.dataset.btI][x.dataset.btF] = x.value; }));
  }

  function bearbeiten(id) {
    const t = structuredClone(S.templates.find(x => x.id === id));
    while (t.tasten.length < S.max) t.tasten.push({ art: "leer" });
    offen = { ...t, telefone: S.geraete.filter(g => g.tasten === id).map(g => g.name), neustart: true };
    editor();
    document.getElementById("bt-editor").scrollIntoView({ behavior: "smooth", block: "start" });
  }

  async function laden() { const r = await api("/api/cisco/tasten"); if (offen) merken(); S = r; malen(); }

  karte.addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target, btn = f.querySelector("button[type=submit]"), msg = f.querySelector(".msg");
    btn.disabled = true;
    try {
      if (f.id === "f-bt-neu") {
        const r = await api("/api/cisco/tasten", { method: "POST", body: JSON.stringify({ name: f.name.value, vorlage: f.vorlage.value }) });
        if (!r.ok) { showMsg(msg, false, r.error || "Fehler"); return; }
        S = r; offen = null; malen(); bearbeiten(r.id);
        return;
      }
      merken();
      const { id, name, standard, tasten, telefone, neustart } = offen;
      const r = await api(url(id), { method: "PUT", body: JSON.stringify({ name, standard, tasten, telefone, neustart }) });
      if (!r.ok) { showMsg(msg, false, r.error || "Fehler"); return; }
      S = r; malen();
      showMsg(document.querySelector("#f-bt .msg"), true, r.neu_gestartet.length ? `Gespeichert, Neustart: ${r.neu_gestartet.join(", ")}.` : "Gespeichert.");
      dispatchEvent(new Event("cisco-geaendert"));
    } finally { btn.disabled = false; }
  });

  karte.addEventListener("change", (e) => {
    const x = e.target;
    if (x.name === "telefon" && x.closest("#f-bt")) { merken(); document.getElementById("bt-hinweise").innerHTML = hinweise(); return; }
    if (!x.dataset.btF || x.dataset.btF === "label") return;
    const i = +x.closest("[data-bt-i]").dataset.btI, t = offen.tasten[i], vorher = t.art;
    merken();
    if (x.dataset.btF === "art") {
      if (!(vorher.startsWith("blf") && t.art.startsWith("blf"))) { t.number = ""; t.label = ""; }
      editor();
    } else if (t.art.startsWith("blf") && !t.label) {
      t.label = (S.anschluesse.find(a => a.nummer === t.number) || {}).name || "";
      editor();
    }
  });

  karte.addEventListener("click", async (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    const d = b.dataset;
    if (d.btEdit) bearbeiten(d.btEdit);
    else if (d.btZu) { offen = null; document.getElementById("bt-editor").hidden = true; }
    else if (d.btWeg) {
      if (!confirm("Phone-Button-Template löschen?")) return;
      const r = await api(url(d.btWeg), { method: "DELETE" });
      if (!r.ok) { alert(r.error || "Fehler"); return; }
      if (offen && offen.id === d.btWeg) offen = null;
      S = r; malen();
    }
  });

  const oeffnen = () => { if (location.hash === "#cisco") { if (!S) malen(); laden(); } };
  addEventListener("hashchange", oeffnen);
  oeffnen();
})();
