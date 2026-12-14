// Startseite im Betrieb ohne CME (ANLAGE=asterisk, static/anlage.html): Helfer für die übrigen Karten, Reiter und
// der Tab „Anlage“ mit Anschlüssen, Geräten, Gruppen und Standorten. Server: anlage_asterisk.py, Geräte phoneapp.py
const META = { anlage: "asterisk" };
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const badge = (cls, txt) => `<span class="badge ${cls}">${esc(txt)}</span>`;
function showMsg(el, ok, text) { el.className = "msg " + (ok ? "ok" : "bad"); el.textContent = text; }

async function api(path, opts = {}) {
  let r;
  try { r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts }); }
  catch { return { ok: false, error: "cme-web ist nicht erreichbar." }; }
  if (r.status === 401) {   // Sitzung abgelaufen -> zur Anmeldung
    location.href = "/login?next=" + encodeURIComponent(location.pathname);
    return { ok: false, error: "Nicht angemeldet" };
  }
  let j; try { j = await r.json(); } catch { j = { ok: false, error: `HTTP ${r.status}` }; }
  if (!r.ok && j.ok === undefined) j.ok = false;
  return j;
}

// ---------- Reiter ----------
(() => {
  const style = document.createElement("style");
  style.textContent = `
    nav.tabs { display: flex; gap: 4px; border-bottom: 1px solid var(--line); margin: 0 0 18px; flex-wrap: wrap; }
    nav.tabs button { border: none; border-bottom: 2px solid transparent; border-radius: 0; background: none;
      padding: 10px 14px; color: var(--muted); font-weight: 500; }
    nav.tabs button.active { color: var(--accent); border-bottom-color: var(--accent); }
    .geraet { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; padding: 4px 0; }
    .zugang td { padding: 4px 12px 4px 0; border: none; }`;
  document.head.appendChild(style);
  const panels = [...document.querySelectorAll("section.tab-panel")], nav = $("nav.tabs");
  nav.innerHTML = panels.map(p => `<button type="button" data-tab="${p.id.slice(4)}">${esc(p.dataset.label)}</button>`).join("");
  const show = () => {
    const p = panels.find(p => p.id === "tab-" + location.hash.slice(1)) || panels[0];
    panels.forEach(x => { x.hidden = x !== p; });
    nav.querySelectorAll("button").forEach(b => b.classList.toggle("active", "tab-" + b.dataset.tab === p.id));
  };
  nav.addEventListener("click", (e) => { if (e.target.dataset.tab) location.hash = e.target.dataset.tab; });
  addEventListener("hashchange", show);
  show();
  (async () => {
    const [meta, me] = await Promise.all([api("/api/meta"), api("/api/me")]);
    $("#demo").hidden = !meta.demo;
    if (me.user) {
      $("#user-name").textContent = me.user.name + (me.user.provider ? ` (${me.user.provider})` : "");
      $("#user").hidden = false;
    }
  })();
})();

// ---------- Tab „Anlage“ ----------
(() => {
  let D = null, APPS = {}, offen = "";          // offen: welche Zeile ein Formular zeigt, z. B. "anschluss/21"
  const url = (art, key) => `/api/anlage/${art}/${encodeURIComponent(key)}`;
  const geraetUrl = (name, was = "") => `/api/phoneapp/mobiles/${encodeURIComponent(name)}${was}`;
  const zeit = (t) => new Date(t * 1000).toLocaleString("de-DE", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
  const wahl = (liste, wert) => liste.map(([k, t]) =>
    `<option value="${esc(k)}" ${String(k) === String(wert ?? "") ? "selected" : ""}>${esc(t)}</option>`).join("");

  const zustand = (name) => {
    const a = APPS[name.toLowerCase()];
    if (!a) return badge("warn", "noch nie angemeldet");
    if (a.state === "angemeldet") return badge("ok", "angemeldet") + (a.ip ? ` <span class="muted mono">${esc(a.ip)}</span>` : "");
    if (a.state === "abgemeldet") return badge("warn", "abgemeldet, klingelt nicht");
    return badge("bad", `abgelaufen seit ${zeit(a.until)}`);
  };

  const geraet = (g) => `<div class="geraet"><span class="mono">${esc(g.name)}</span>
      <span class="muted">${g.art === "telefon" ? "Telefon" : "App"}</span> ${zustand(g.name)}
      ${g.art === "telefon" ? "" : `<button class="small" data-act="qr" data-name="${esc(g.name)}">QR-Code</button>`}
      <button class="small" data-act="kennwort" data-art="${esc(g.art)}" data-name="${esc(g.name)}">Neues Kennwort</button>
      <button class="small danger" data-act="geraet-weg" data-name="${esc(g.name)}">Entfernen</button></div>`;

  const formAnschluss = (a) => `<form data-form="anschluss" data-key="${esc(a ? a.nummer : "")}">
      <div class="row"><div><label>Nummer</label><input name="nummer" required inputmode="numeric" pattern="[1-9][0-9]{1,4}"
          title="2 bis 5 Ziffern" placeholder="24" value="${esc(a ? a.nummer : "")}" ${a ? "disabled" : ""}></div>
        <div><label>Name (zeigen die anderen Geräte an)</label><input name="name" required maxlength="60" value="${esc(a ? a.name : "")}"></div></div>
      <div class="row"><div><label>Standort</label><select name="standort">${wahl(D.standorte.map(s => [s.id, s.name]), a && a.standort)}</select></div>
        <div>${D.rufnummern.length ? `<label>Absender nach draußen</label><select name="abgehend">${wahl([["", "wie der Standort"],
          ...D.rufnummern.map(r => [r.e164, r.e164])], a && a.abgehend)}</select>` : ""}</div></div>
      <div class="actions"><button class="primary" type="submit">${a ? "Speichern" : "Anlegen"}</button></div><div class="msg"></div></form>`;

  const formGeraet = (a) => `<form data-form="geraet" data-key="${esc(a.nummer)}">
      <div class="row"><div><label>Art</label><select name="art">${wahl([["app", "App (iPhone, iPad, Mac, Android, Windows)"],
          ["telefon", "Telefon (Tischtelefon, DECT-Basis)"]], "app")}</select></div>
        <div><label>Gerätename (ohne Leerzeichen, eindeutig)</label><input name="name" required maxlength="20" pattern="[A-Za-z0-9]{3,20}"
          title="3 bis 20 Buchstaben und Ziffern" placeholder="iPhoneKueche"></div></div>
      <div class="actions"><button class="primary" type="submit">Gerät anlegen</button></div><div class="msg"></div></form>`;

  const formGruppe = (g) => `<form data-form="gruppe" data-key="${esc(g ? g.nummer : "")}">
      <div class="row"><div><label>Nummer</label><input name="nummer" required inputmode="numeric" pattern="[1-9][0-9]{1,4}" title="2 bis 5 Ziffern"
          placeholder="30" value="${esc(g ? g.nummer : "")}" ${g ? "disabled" : ""}></div>
        <div><label>Name</label><input name="name" required maxlength="60" value="${esc(g ? g.name : "")}"></div></div>
      <div class="row"><div><label>Klingelt bei</label><div style="display:flex;flex-wrap:wrap;gap:4px 18px">${D.anschluesse.map(a =>
          `<label class="check" style="margin:0"><input type="checkbox" name="m" value="${esc(a.nummer)}" ${g && g.mitglieder.includes(a.nummer)
            ? "checked" : ""}> ${esc(a.nummer)} ${esc(a.name)}</label>`).join("")}</div></div>
        <div><label>Klingeldauer in Sekunden</label><input name="sekunden" type="number" min="5" max="120" value="${esc(g ? g.sekunden : 30)}"></div></div>
      <div class="actions"><button class="primary" type="submit">${g ? "Speichern" : "Anlegen"}</button></div><div class="msg"></div></form>`;

  const formStandort = (s) => `<form data-form="standort" data-key="${esc(s ? s.id : "neu")}">
      <div class="row"><div><label>Name</label><input name="name" required maxlength="60" value="${esc(s ? s.name : "")}"></div>
        <div><label>Vorwahl (für Anrufe ohne Vorwahl)</label><input name="vorwahl" inputmode="numeric" placeholder="06187"
          value="${esc(s && s.vorwahl ? "0" + s.vorwahl : "")}"></div></div>
      <div class="actions"><button class="primary" type="submit">${s ? "Speichern" : "Anlegen"}</button></div><div class="msg"></div></form>`;

  const knoepfe = (art, key) => `<div class="actions">
      <button class="small" data-act="auf" data-id="${art}/${esc(key)}">${offen === `${art}/${key}` ? "Schließen" : "Bearbeiten"}</button>
      <button class="small danger" data-act="weg" data-art="${art}" data-key="${esc(key)}">Löschen</button></div>`;
  const neu = (art, text, form) => `<div class="body" style="border-top:1px solid var(--line)">${offen === `${art}/neu`
      ? form() + `<button class="small" data-act="auf" data-id="${art}/neu" style="margin-top:8px">Abbrechen</button>`
      : `<button class="primary" data-act="auf" data-id="${art}/neu">${text}</button>`}</div>`;

  function render() {
    const mehrere = D.standorte.length > 1, ort = Object.fromEntries(D.standorte.map(s => [s.id, s.name]));
    const name = Object.fromEntries(D.anschluesse.map(a => [a.nummer, a.name]));
    $("#anschluss-card").innerHTML = `<h2>Anschlüsse <span class="count">(${D.anschluesse.length})</span></h2>
      <div class="body"><div class="hint">Ein Anschluss ist eine interne Nummer. Alle seine Geräte klingeln gemeinsam, ein gehaltenes
        Gespräch lässt sich an jedem davon mit <b>Übernehmen</b> oder <b class="mono">*8</b> weiterführen.</div>
        <label class="check"><input type="checkbox" id="hinweis-ruf" ${D.einstellungen.hinweis_ruf ? "checked" : ""}>
          Tischtelefone klingeln kurz, wenn ein Gespräch länger als 3 Sekunden gehalten wird. Abheben übernimmt es.</label></div>
      <table><thead><tr><th>Nummer</th><th>Name</th>${mehrere ? "<th>Standort</th>" : ""}<th>Geräte</th><th></th></tr></thead><tbody>
      ${D.anschluesse.map(a => `<tr><td class="mono">${esc(a.nummer)}</td><td>${esc(a.name)}</td>
        ${mehrere ? `<td>${esc(ort[a.standort])}</td>` : ""}
        <td>${a.geraete.map(geraet).join("") || '<span class="muted">noch keins</span>'}
          <div><button class="small" data-act="auf" data-id="geraet/${esc(a.nummer)}">${offen === `geraet/${a.nummer}` ? "Abbrechen" : "+ Gerät"}</button></div>
          ${offen === `geraet/${a.nummer}` ? formGeraet(a) : ""}</td>
        <td>${knoepfe("anschluss", a.nummer)}</td></tr>
        ${offen === `anschluss/${a.nummer}` ? `<tr><td colspan="5">${formAnschluss(a)}</td></tr>` : ""}`).join("")
        || `<tr><td colspan="5" class="empty">Noch kein Anschluss.</td></tr>`}</tbody></table>
      ${neu("anschluss", "Anschluss anlegen", formAnschluss)}`;
    $("#gruppe-card").innerHTML = `<h2>Gruppen <span class="count">(${D.gruppen.length})</span></h2>
      <div class="body"><div class="hint">Eine Gruppe klingelt bei mehreren Anschlüssen gleichzeitig.</div></div>
      <table><thead><tr><th>Nummer</th><th>Name</th><th>Klingelt bei</th><th>Dauer</th><th></th></tr></thead><tbody>
      ${D.gruppen.map(g => `<tr><td class="mono">${esc(g.nummer)}</td><td>${esc(g.name)}</td>
        <td>${g.mitglieder.map(m => `<span class="mono">${esc(m)}</span> ${esc(name[m])}`).join("<br>")}</td><td>${esc(g.sekunden)} s</td>
        <td>${knoepfe("gruppe", g.nummer)}</td></tr>
        ${offen === `gruppe/${g.nummer}` ? `<tr><td colspan="5">${formGruppe(g)}</td></tr>` : ""}`).join("")
        || `<tr><td colspan="5" class="empty">Noch keine Gruppe.</td></tr>`}</tbody></table>
      ${D.anschluesse.length ? neu("gruppe", "Gruppe anlegen", formGruppe) : ""}`;
    $("#standort-card").innerHTML = `<h2>Standorte <span class="count">(${D.standorte.length})</span></h2>
      <table><thead><tr><th>Name</th><th>Vorwahl</th><th></th></tr></thead><tbody>
      ${D.standorte.map(s => `<tr><td>${esc(s.name)}</td><td class="mono">${s.vorwahl ? "0" + esc(s.vorwahl) : '<span class="muted">–</span>'}</td>
        <td>${knoepfe("standort", s.id)}</td></tr>
        ${offen === `standort/${s.id}` ? `<tr><td colspan="3">${formStandort(s)}</td></tr>` : ""}`).join("")}</tbody></table>
      ${neu("standort", "Standort anlegen", formStandort)}`;
  }

  function hinweis(text) {
    const e = $("#errors");
    e.textContent = text || "";
    e.style.display = text ? "block" : "none";
  }

  async function load() {
    const [j, sl] = await Promise.all([api("/api/anlage"), api("/api/sharedline")]);
    if (!j.ok) { hinweis(j.error || "Fehler beim Laden"); return; }
    D = j;
    APPS = Object.fromEntries((sl.apps || []).map(a => [a.name.toLowerCase(), a]));
    hinweis(j.meldung);
    render();
  }

  // Zugangsdaten gibt der Server nur einmal heraus
  async function zugang(name) {
    const z = await api(geraetUrl(name, "/zugang"));
    if (!z.ok) { alert(z.error || "Fehler"); return; }
    const zeilen = [["Registrar / Server", z.server], ["Port", z.port], ["Transport", "UDP"], ["Domain", z.domain],
                    ["Benutzername / Rufnummer", z.number], ["Anmeldename (Auth-Name)", z.username], ["Kennwort", z.password]];
    const box = document.createElement("div");
    box.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;z-index:1000";
    box.innerHTML = `<div role="dialog" style="background:var(--card);padding:20px;border-radius:10px;max-width:520px">
      <h3 style="margin-top:0">${esc(name)} einrichten</h3>
      <div class="hint">Diese Werte am Telefon eintragen. Das Kennwort erscheint nur dieses eine Mal, danach hilft <b>Neues Kennwort</b>.</div>
      <table class="zugang">${zeilen.map(([t, w]) => `<tr><td class="muted">${t}</td><td class="mono">${esc(w)}</td>
        <td><button class="small" data-kopie="${esc(w)}">Kopieren</button></td></tr>`).join("")}</table>
      <div class="actions" style="margin-top:12px"><button class="primary" data-zu>Fertig</button></div></div>`;
    box.addEventListener("click", async (e) => {
      if ("zu" in e.target.dataset) box.remove();
      else if (e.target.dataset.kopie !== undefined) {
        e.target.textContent = await kopieren(e.target.dataset.kopie) ? "Kopiert" : "Bitte markieren";
      }
    });
    document.body.appendChild(box);
  }

  async function qr(name) {
    const r = await api(geraetUrl(name, "/onboarding"), { method: "POST", body: "{}" });
    if (r.ok) showOnboarding(r); else alert(r.error || "Fehler");
  }

  $("#tab-anlage").addEventListener("click", async (e) => {
    const b = e.target.closest("button[data-act]");
    if (!b) return;
    const { act, name, art, key } = b.dataset;
    if (act === "auf") { offen = offen === b.dataset.id ? "" : b.dataset.id; return render(); }
    let r = { ok: true };
    b.disabled = true;
    if (act === "weg") {
      if (confirm(`${{ anschluss: "Anschluss", gruppe: "Gruppe", standort: "Standort" }[art]} wirklich löschen?`))
        r = await api(url(art, key), { method: "DELETE" });
    } else if (act === "geraet-weg") {
      if (confirm(`${name} entfernen? Das Gerät kann sich danach nicht mehr anmelden.`)) r = await api(geraetUrl(name), { method: "DELETE" });
    } else if (act === "kennwort") {
      if (confirm(art === "telefon" ? `Neues Kennwort für ${name}? Das Telefon kann sich erst damit wieder anmelden.`
                                    : `Neues Kennwort für ${name}? Die App holt es sich beim nächsten Abruf.`)) {
        r = await api(geraetUrl(name, "/password"), { method: "POST", body: "{}" });
        if (r.ok && art === "telefon") await zugang(name);
      }
    } else if (act === "qr") await qr(name);
    b.disabled = false;
    if (!r.ok) { alert(r.error || "Fehler"); return; }
    if (act !== "qr") load();
  });

  $("#tab-anlage").addEventListener("change", async (e) => {
    if (e.target.id !== "hinweis-ruf") return;
    const r = await api("/api/anlage/einstellungen", { method: "PUT", body: JSON.stringify({ hinweis_ruf: e.target.checked }) });
    if (!r.ok) alert(r.error || "Fehler");
    load();
  });

  $("#tab-anlage").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target, art = f.dataset.form, btn = f.querySelector("button[type=submit]"), v = (n) => f[n] ? f[n].value.trim() : "";
    const key = f.dataset.key || v("nummer");
    let r;
    btn.disabled = true;
    if (art === "geraet") {
      r = await api("/api/phoneapp/mobiles", { method: "POST", body: JSON.stringify({ name: v("name"), dn: key, art: v("art") }) });
    } else {
      const b = { neu: !f.dataset.key, name: f.elements.name.value };
      if (art === "anschluss") Object.assign(b, { standort: v("standort"), abgehend: v("abgehend") });
      if (art === "gruppe") Object.assign(b, { sekunden: v("sekunden"),
        mitglieder: [...f.querySelectorAll("input[name=m]:checked")].map(i => i.value) });
      if (art === "standort") b.vorwahl = v("vorwahl");
      r = await api(url(art, key), { method: "PUT", body: JSON.stringify(b) });
    }
    btn.disabled = false;
    if (!r.ok) { showMsg(f.querySelector(".msg"), false, r.error || "Fehler"); return; }
    offen = "";
    const gname = v("name"), gart = v("art");
    await load();
    if (art === "geraet") await (gart === "telefon" ? zugang(gname) : qr(gname));
  });

  load();
  // Anmeldungen auffrischen, solange niemand ein Formular offen hat
  setInterval(() => { if (!document.hidden && !offen && !$("#tab-anlage").hidden) load(); }, 15000);
})();
