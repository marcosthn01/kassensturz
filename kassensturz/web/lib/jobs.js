// Follow a background job (bank sync) and answer its questions: app approval, TAN, choices.

import { api } from "./api.js";
import { busy, html, icon, sheet, showError, toast } from "./dom.js";

const SUMMARY_LABELS = { buchungen_neu: "neue Buchungen", konten: "Konten", positionen: "Depotpositionen", belege_neu: "neue Belege", mails_geprueft: "Mails geprüft" };

function summary(result) {
  if (!result || typeof result !== "object") return "";
  return Object.entries(result)
    .filter(([key, value]) => SUMMARY_LABELS[key] && typeof value === "number")
    .map(([key, value]) => `${value} ${SUMMARY_LABELS[key]}`)
    .join(", ");
}

/**
 * Show a job until it finishes. Returns the final job object.
 * Small, quiet jobs only show a toast; a sheet opens as soon as the job asks something.
 */
export function followJob(job, { title } = {}) {
  return new Promise((resolve) => {
    let dialog = null;
    let lastPromptKey = "";
    let stopped = false;

    const openDialog = () => {
      if (dialog) return;
      dialog = sheet(title || job.title || "Aktualisieren", html`<div data-job></div>`, {
        onClose: () => {
          dialog = null;
        },
      });
    };

    const renderPrompt = (current) => {
      openDialog();
      const box = dialog.body.querySelector("[data-job]");
      const prompt = current.prompt;
      const key = JSON.stringify(prompt);
      if (key === lastPromptKey) return;
      lastPromptKey = key;
      if (!prompt) {
        box.innerHTML = String(html`<div class="row"><span class="spinner"></span><span class="muted">${current.log?.at(-1) || "Läuft …"}</span></div>`);
        return;
      }
      if (prompt.kind === "wait") {
        box.innerHTML = String(html`
          <div class="callout info">${icon("phone")}<div><div class="title">${prompt.app ? `${prompt.app}-App öffnen` : "Bitte bestätigen"}</div>
          <div class="text">${prompt.message}</div></div></div>
          <div class="row mt-2"><span class="spinner"></span><span class="muted small">Warte auf deine Bestätigung …</span></div>
          <div class="sheet-actions"><button class="btn" data-cancel>Abbrechen</button></div>`);
      } else if (prompt.kind === "choice") {
        box.innerHTML = String(html`
          <p>${prompt.message}</p>
          <div class="stack" style="gap:8px">${(prompt.options || []).map((option) => html`<button class="btn block" data-choice="${option}">${option}</button>`)}</div>
          <div class="sheet-actions"><button class="btn ghost" data-cancel>Abbrechen</button></div>`);
      } else {
        box.innerHTML = String(html`
          <form data-answer>
            <p>${prompt.message}</p>
            ${prompt.image ? html`<img src="${prompt.image}" alt="TAN-Grafik" style="max-width:240px;display:block;margin:8px auto 14px;background:#fff;padding:8px;border-radius:10px">` : ""}
            <label class="field"><span>${prompt.kind === "code" ? "Code" : "Antwort"}</span>
              <input class="input" name="value" autocomplete="one-time-code" inputmode="${prompt.kind === "code" ? "numeric" : "text"}" type="${prompt.secret ? "password" : "text"}" required></label>
            <div class="sheet-actions"><button type="button" class="btn ghost" data-cancel>Abbrechen</button><button class="btn primary">Senden</button></div>
          </form>`);
        box.querySelector("input")?.focus();
      }
      box.querySelector("[data-cancel]")?.addEventListener("click", () => api.post(`/api/jobs/${current.id}/cancel`).catch(showError));
      box.querySelectorAll("[data-choice]").forEach((button) =>
        button.addEventListener("click", () => api.post(`/api/jobs/${current.id}/answer`, { value: button.dataset.choice }).catch(showError)),
      );
      box.querySelector("[data-answer]")?.addEventListener("submit", (event) => {
        event.preventDefault();
        const value = event.target.elements.value.value;
        busy(event.target.querySelector(".btn.primary"), () => api.post(`/api/jobs/${current.id}/answer`, { value })).catch(showError);
      });
    };

    const finish = (current) => {
      stopped = true;
      if (current.status === "done") {
        const text = summary(current.result);
        toast(`${current.title.replace(" aktualisieren", "")}: aktualisiert${text ? ` (${text})` : ""}.`);
        dialog?.close();
      } else if (current.status === "cancelled") {
        toast("Abgebrochen.");
        dialog?.close();
      } else {
        openDialog();
        const box = dialog.body.querySelector("[data-job]");
        box.innerHTML = String(html`
          <div class="callout ${current.status === "needs_user" ? "warn" : "alert"}">${icon("alert")}
            <div><div class="title">${current.status === "needs_user" ? "Aktion nötig" : "Das hat nicht geklappt"}</div><div class="text">${current.error || "Unbekannter Fehler"}</div></div></div>
          <div class="sheet-actions"><button class="btn primary" data-close>OK</button></div>`);
      }
      resolve(current);
    };

    const poll = async () => {
      if (stopped) return;
      try {
        const current = await api.get(`/api/jobs/${job.id}`);
        if (current.finished_at) return finish(current);
        if (current.prompt) renderPrompt(current);
        else if (dialog) renderPrompt(current);
      } catch (error) {
        if (error.status === 404) return finish({ ...job, status: "error", error: "Der Vorgang ist nicht mehr bekannt (Server neu gestartet?)." });
      }
      setTimeout(poll, 1000);
    };
    toast(`${job.title || "Aktualisierung"} läuft …`);
    poll();
  });
}
