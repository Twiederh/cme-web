// Tab "Fax" der Anlage ohne CME: Faxe senden, empfangene und gesendete Faxe. Server: fax_anlage.py (/api/fax) und faxablage.py.
// Die Faxnummern selbst verwaltet anlage.js (Karte #fax-card). Nutzt die Helfer aus anlage.html ($, esc, api, badge, showMsg).
(() => {
  const box = document.getElementById("faxablage-card");
  if (!box) return;
  let F = null, lastSender = "";
  const zeit = (t) => t ? new Date(t * 1000).toLocaleString("de-DE", { day: "2-digit", month: "2-digit", year: "2-digit", hour: "2-digit", minute: "2-digit" }) : "";
  const knopf = (href, text, extra = "") => `<a class="btn" style="text-decoration:none;padding:2px 8px;font-size:12px" ${extra} href="${href}">${text}</a>`;

  async function load() {
    F = await api("/api/fax");
    render();
  }

  function render() {
    if (!F || !F.ok) { box.innerHTML = `<h2>Faxe</h2><div class="body"><div class="msg bad" style="display:block">${esc((F && F.error) || "Fehler")}</div></div>`; return; }
    const absender = F.absender.map(a => `<option value="${esc(a.nummer)}" ${a.nummer === lastSender ? "selected" : ""} ${a.abgehend ? "" : "disabled"}>${
      esc(`${a.art === "fax" ? "Fax " : ""}${a.nummer}${a.name ? " – " + a.name : ""}${a.abgehend ? "" : " (keine Rufnummer nach draußen)"}`)}</option>`).join("");
    box.innerHTML = `<h2>Fax senden</h2>
      <div class="body"><form id="f-faxsend" autocomplete="off">
        <div class="row"><div><label>An (Faxnummer)</label><input name="to" required inputmode="tel" placeholder="06187 1234"></div>
          <div><label>Absender</label><select name="from" required>${absender || '<option value="">(keine Faxnummer und kein Anschluss)</option>'}</select></div></div>
        <div class="row"><div><label>PDF</label><input name="file" type="file" accept="application/pdf,.pdf" required></div>
          <div><label>Kopfzeile <span class="muted">(oben auf jeder Seite)</span></label><input name="header" maxlength="50" placeholder="z. B. Firma Muster"></div></div>
        <div class="hint">Gesendet wird über die Leitung der Rufnummer, die der Absender nach draußen zeigt, mit dessen Rechten (Ausland nur mit Freigabe
          der Leitung). Unterstützt die Leitung T.38, lässt sich das bei der Leitung einschalten, sonst geht das Fax als Ton (G.711).</div>
        <div class="actions"><button class="primary" type="submit">Senden</button></div><div class="msg" id="m-faxsend"></div></form></div>
      <h2 style="border-top:1px solid var(--line)">Gesendet <span class="count">(${F.sent.length})</span></h2>
      ${F.sent.length ? `<table><thead><tr><th>Zeit</th><th>An</th><th>Von</th><th>Datei</th><th>Seiten</th><th>Status</th><th></th></tr></thead><tbody>
        ${F.sent.map(j => `<tr><td>${zeit(j.time)}</td><td class="mono">${esc(j.to)}</td><td class="mono">${esc(j.from)}</td><td>${esc(j.file)}</td>
          <td>${esc(j.status === "SUCCESS" ? (j.sent || j.pages) : j.pages)}</td>
          <td>${j.status === "calling" ? badge("neutral", "wird gesendet …") : j.status === "SUCCESS" ? badge("ok", "gesendet") : badge("bad", "fehlgeschlagen")}
            ${j.error && j.status !== "SUCCESS" ? `<span class="muted">${esc(j.error)}</span>` : ""}${j.tries > 1 ? ` <span class="muted">(${esc(j.tries)}. Versuch)</span>` : ""}</td>
          <td><div class="actions">${j.pdf ? knopf(`/api/vmapps/fax/sent/${encodeURIComponent(j.id)}.pdf`, "PDF", 'target="_blank"') : ""}
            ${j.status === "FAILED" ? `<button class="small" data-fax-nochmal="${esc(j.id)}">Nochmal</button>` : ""}
            ${j.status !== "calling" ? `<button class="small danger" data-fax-gesendet-weg="${esc(j.id)}">Löschen</button>` : ""}</div></td></tr>`).join("")}
        </tbody></table>` : `<div class="body"><div class="empty">Noch nichts gesendet.</div></div>`}
      <h2 style="border-top:1px solid var(--line)">Empfangen <span class="count">(${F.received.length})</span></h2>
      ${F.received.length ? `<table><thead><tr><th>Zeit</th><th>An</th><th>Von</th><th>Seiten</th><th>Status</th><th></th></tr></thead><tbody>
        ${F.received.map(r => `<tr><td>${zeit(r.time)}</td><td>${esc(r.name || r.number)}</td><td class="mono">${esc(r.caller || r.station || "unbekannt")}</td>
          <td>${esc(r.pages)}</td><td>${r.status === "SUCCESS" ? badge("ok", "empfangen") : badge("bad", r.status || "Fehler")}
            ${r.mailed ? '<span class="muted">✉</span>' : (r.email ? badge("warn", "Mail fehlgeschlagen") : "")}</td>
          <td><div class="actions">${r.pdf ? knopf(`/api/vmapps/fax/files/${encodeURIComponent(r.id)}.pdf`, "PDF", 'target="_blank"')
              + knopf(`/api/vmapps/fax/files/${encodeURIComponent(r.id)}.pdf?download=1`, "⤓", 'title="Herunterladen"') : ""}
            <button class="small danger" data-fax-empfangen-weg="${esc(r.id)}">Löschen</button></div></td></tr>`).join("")}
        </tbody></table>` : `<div class="body"><div class="empty">Noch keine Faxe empfangen.</div></div>`}`;
  }

  box.addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target, btn = f.querySelector("button[type=submit]");
    lastSender = f.elements.from.value;
    btn.disabled = true;
    showMsg($("#m-faxsend"), true, "PDF wird umgerechnet …");
    let j;
    try {
      const r = await fetch("/api/vmapps/fax/send", { method: "POST", body: new FormData(f), headers: { "X-CME-Request": "1" } });
      if (r.status === 401) { location.href = "/login?next=" + encodeURIComponent(location.pathname); return; }
      j = r.status === 413 ? { ok: false, error: "Die Datei ist zu groß." } : await r.json().catch(() => ({ ok: false, error: `HTTP ${r.status}` }));
    } catch { j = { ok: false, error: "cme-web ist nicht erreichbar." }; }
    btn.disabled = false;
    if (!j.ok) { showMsg($("#m-faxsend"), false, j.error || "Fehler"); return; }
    await load();
    showMsg($("#m-faxsend"), true, `Fax an ${j.job.to} (${j.job.pages} Seite${j.job.pages === 1 ? "" : "n"}) wird gesendet.`);
  });

  box.addEventListener("click", async (e) => {
    const d = e.target.dataset || {};
    let j = null;
    if (d.faxNochmal) {
      e.target.disabled = true;
      j = await api(`/api/vmapps/fax/sent/${encodeURIComponent(d.faxNochmal)}/retry`, { method: "POST", body: "{}" });
    } else if (d.faxGesendetWeg) {
      if (!confirm("Gesendetes Fax aus der Liste löschen?")) return;
      j = await api(`/api/vmapps/fax/sent/${encodeURIComponent(d.faxGesendetWeg)}`, { method: "DELETE" });
    } else if (d.faxEmpfangenWeg) {
      if (!confirm("Fax löschen?")) return;
      j = await api(`/api/vmapps/fax/files/${encodeURIComponent(d.faxEmpfangenWeg)}`, { method: "DELETE" });
    } else return;
    if (!j.ok) { e.target.disabled = false; alert(j.error || "Fehler"); return; }
    load();
  });

  // erst laden, wenn der Tab offen ist; solange ein Fax gesendet wird, alle 5 s nachsehen
  const offen = () => location.hash === "#merkmale";
  addEventListener("hashchange", () => { if (offen()) load(); });
  document.addEventListener("click", (e) => { if (e.target.closest("button[data-tab='merkmale']")) setTimeout(() => offen() && load(), 0); });
  setInterval(() => { if (offen() && !document.hidden && F && F.ok && F.sent.some(j => j.status === "calling")) load(); }, 5000);
  window.faxAblageLaden = () => { if (offen()) load(); };
  if (offen()) load();
})();
