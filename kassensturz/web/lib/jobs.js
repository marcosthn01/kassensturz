// Follow a background job (a bank sync) until it ends. A job never asks anything: there is no
// question, no code entry and no answer endpoint (security-model §3.2, api-contract §2.12). This
// module only shows that the job runs, and its result. Polling is passive: it never sends the
// activity header, so an open sync cannot keep a session alive (security-model §3.7).

import { api, epoch } from "./api.js";
import { html, icon, sheet, toast } from "./dom.js";
import { commandBlock } from "./shared.js";

const POLL_MS = 1000;
const MAX_FAILURES = 60;
const FINAL = new Set(["done", "error", "needs_user", "cancelled"]);

const SUMMARY_LABELS = {
  buchungen_neu: ["neue Buchung", "neue Buchungen"],
  konten: ["Konto", "Konten"],
  positionen: ["Depotposition", "Depotpositionen"],
};

// api-contract §5.4: one sentence per error_kind; job.error (a fixed German text) follows below it.
const KIND_TEXT = {
  consent: "Die Freigabe bei der Bank muss erneuert werden.",
  credentials: "Der Bankzugang muss am Mac neu eingerichtet werden.",
  bank_down: "Die Bank ist gerade nicht erreichbar. Versuch es später noch einmal.",
  rate_limit: "Für heute lässt die Bank keine weiteren Abrufe zu.",
  network: "Keine Verbindung zum Internet. Prüfe dein WLAN oder den Mobilfunk.",
  locked: "Bitte einmal mit deinem Passwort anmelden.",
};

/** „3 neue Buchungen, 2 Konten" from a job result (only the known counters). */
export function jobSummary(result) {
  if (!result || typeof result !== "object") return "";
  return Object.entries(SUMMARY_LABELS)
    .filter(([key]) => Number.isInteger(result[key]))
    .map(([key, [one, many]]) => `${result[key]} ${result[key] === 1 ? one : many}`)
    .join(", ");
}

function jobName(job) {
  const title = typeof job?.title === "string" && job.title ? job.title : "Aktualisierung";
  return title.replace(/ aktualisieren$/, "");
}

function showProblem(job) {
  const lead = KIND_TEXT[job.error_kind] || "";
  const detail = typeof job.error === "string" && job.error ? job.error : "Das hat nicht geklappt.";
  const warn = job.status === "needs_user" || job.error_kind === "consent" || job.error_kind === "locked";
  // The command never sits inside the sentence: the shared Mac block shows it copyable (lead decision 6).
  const link = job.error_kind === "consent"
    ? html`<a class="btn block mt-2" href="#/konten/verbindungen" data-close>Zu den Bankverbindungen</a>`
    : job.error_kind === "credentials" ? commandBlock("kassensturz bank") : "";
  const s = sheet(typeof job.title === "string" && job.title ? job.title : "Aktualisieren", html`
    <div class="callout ${warn ? "warn" : "alert"}">${icon("alert")}
      <div><div class="title">${lead || (warn ? "Aktion nötig" : "Das hat nicht geklappt")}</div>
      ${lead && lead === detail ? "" : html`<div class="text">${detail}</div>`}</div></div>${link}`,
  { foot: html`<button type="button" class="btn primary block" data-close>OK</button>` });
  return s.done;
}

/**
 * Follow a job until it ends: a toast while it runs, a toast with the counts when done, a sheet
 * with the fixed German error otherwise. Resolves with the final job object; never settles if the
 * screen is wiped meanwhile (idle lock, logout).
 *   followJob(job, {quiet}) – quiet: no start toast.
 */
export function followJob(job, { quiet = false } = {}) {
  const startEpoch = epoch();
  const id = encodeURIComponent(String(job?.id ?? ""));
  return new Promise((resolve) => {
    let failures = 0;
    const finish = (current) => {
      if (epoch() !== startEpoch) return;
      if (current.status === "done") {
        const text = jobSummary(current.result);
        toast(`${jobName(current)}: aktualisiert${text ? ` (${text})` : ""}.`);
      } else if (current.status === "cancelled") {
        toast("Abgebrochen.");
      } else {
        showProblem(current);
      }
      resolve(current);
    };
    const poll = async () => {
      if (epoch() !== startEpoch) return;
      try {
        const current = await api.get(`/api/jobs/${id}`, { passive: true });
        failures = 0;
        if (current && (current.finished_at || FINAL.has(current.status))) return finish(current);
      } catch (error) {
        if (error?.status === 404) {
          return finish({ ...job, status: "error", error_kind: "unknown", error: "Der Vorgang ist nicht mehr bekannt. Wurde Kassensturz neu gestartet?" });
        }
        failures += 1;
        if (failures >= MAX_FAILURES) {
          return finish({ ...job, status: "error", error_kind: "unknown", error: "Keine Verbindung zu Kassensturz. Ob der Abruf geklappt hat, siehst du gleich in den Bankverbindungen." });
        }
      }
      setTimeout(poll, POLL_MS);
    };
    if (!quiet) toast(`${jobName(job)} wird aktualisiert …`);
    if (!id) return finish({ ...job, status: "error", error_kind: "unknown", error: "Der Vorgang ist nicht mehr bekannt." });
    poll();
  });
}

/** „Abbrechen" for a running job. */
export function cancelJob(id) {
  return api.post(`/api/jobs/${encodeURIComponent(String(id))}/cancel`);
}
