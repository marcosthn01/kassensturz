// First-run onboarding (design-spec §6): one welcome sheet with a live example of the hero,
// and the iOS home-screen step. No carousel, no coach marks.
//
// Storage: the server flag `intro_seen` (PATCH /api/settings) is the source of truth. The
// screenshot scripts set localStorage["ks-intro-seen"] = "1" to skip the sheet, so it is read
// here, but never written: security-model §3.12 allows only `ks-theme` and the deep link in
// localStorage. Within a session sessionStorage keeps the sheet from showing twice.

import { api } from "./api.js";
import { demoAllowed, html, icon, LOGO, mount, sheet, shellState, hero, tag } from "./dom.js";

const SEEN_KEY = "ks-intro-seen";

/** iOS Safari that is not running as the installed home-screen app. */
export function isIOSSafariNotInstalled() {
  const ua = navigator.userAgent || "";
  const ios = /iphone|ipad|ipod/i.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1);
  if (!ios) return false;
  const standalone = navigator.standalone === true || window.matchMedia?.("(display-mode: standalone)").matches;
  return !standalone;
}

/** True when the welcome sheet is due (§6.1). */
export function welcomeDue(state = shellState) {
  if (state.intro_seen !== false) return false;
  try {
    if (window.localStorage.getItem(SEEN_KEY) === "1") return false;
    if (window.sessionStorage.getItem(SEEN_KEY) === "1") return false;
  } catch {
    /* storage unavailable: rely on the server flag */
  }
  return true;
}

async function markSeen() {
  shellState.intro_seen = true;
  try {
    window.sessionStorage.setItem(SEEN_KEY, "1");
  } catch {
    /* storage unavailable */
  }
  try {
    await api.patch("/api/settings", { intro_seen: true });
  } catch {
    /* the session flag still keeps it from coming back today */
  }
}

function homeScreenContent() {
  return html`<div class="homescreen">
    <span class="homescreen-icon" aria-hidden="true">${icon("share", { size: 28 })}</span>
    <h2 id="homescreen-title">Auf den Home-Bildschirm</h2>
    <p>Dann startet Kassensturz wie eine App und kann dir Mitteilungen schicken.</p>
    <ol class="group" aria-label="So geht es">
      <li class="item"><span class="step-no" aria-hidden="true">1</span><span class="body"><span class="title">Tippe unten auf <span class="hs-glyph" aria-hidden="true">${icon("dots", { size: 17 })}</span><span class="sr-only">die drei Punkte</span> (oder direkt auf <span class="hs-glyph" aria-hidden="true">${icon("share", { size: 17 })}</span> Teilen).</span></span></li>
      <li class="item"><span class="step-no" aria-hidden="true">2</span><span class="body"><span class="title">Tippe auf „Teilen“.</span></span></li>
      <li class="item"><span class="step-no" aria-hidden="true">3</span><span class="body"><span class="title">Wähle „Zum Home-Bildschirm“.</span></span></li>
      <li class="item"><span class="step-no" aria-hidden="true">4</span><span class="body"><span class="title">Lass den Schalter „Als Web-App“ an und tippe „Hinzufügen“.</span></span></li>
    </ol>
    <p class="foot-note">Danach öffnest du Kassensturz über das neue Symbol und meldest dich dort einmal an.</p>
  </div>`;
}

const homeScreenFoot = () => html`<button type="button" class="btn primary block" data-hs="now">Mache ich jetzt</button><button type="button" class="btn plain" data-hs="later">Später</button>`;

/** Home-screen help as its own medium sheet (checklist, Mitteilungen). Resolves "now" | "later". */
export function showHomeScreenHelp() {
  const s = sheet("", homeScreenContent(), { detent: "auto", foot: homeScreenFoot(), ariaLabel: "Auf den Home-Bildschirm" });
  s.element.querySelector(".sheet-foot").addEventListener("click", (event) => {
    const button = event.target.closest("[data-hs]");
    if (button) s.close(button.dataset.hs);
  });
  return s.done.then((value) => value || "later");
}

function welcomeContent(testInstance = false) {
  // The example is a picture of the hero, never a balance: a round amount that appears nowhere else, no
  // date, hidden from screen readers, which read one sentence instead (W23).
  return html`<div class="welcome">
    <span class="welcome-icon" aria-hidden="true">${LOGO}</span>
    <h1 id="welcome-title">Willkommen bei Kassensturz</h1>
    <p class="sr-only">Beispiel: So zeigt Kassensturz, was bis zum Gehalt frei ist.</p>
    <div class="card example" aria-hidden="true">
      ${tag("neutral", "Beispiel", null)}
      ${hero({
        id: "welcome-hero",
        size: "md",
        label: "Noch frei bis zum Gehalt",
        whole: "1.000 €",
        valueLabel: "1.000 Euro",
        status: { tone: "good", text: "Reicht bis zum Gehalt" },
      })}
    </div>
    <p class="lead">Kassensturz liest deine Konten, zieht Miete, Abos und Sparraten ab und zeigt dir, was bis zum Gehalt wirklich frei ist.</p>
    <ul class="welcome-points">
      <li>${icon("doc", { size: 28 })}<span><span class="p-title">Verträge im Blick</span><span class="p-text">Abos und feste Kosten erkennt Kassensturz von selbst – und hilft beim Kündigen.</span></span></li>
      <li>${icon("bell", { size: 28 })}<span><span class="p-title">Rechtzeitig Bescheid</span><span class="p-text">Gehalt da, Preiserhöhung, Kündigungsfrist: direkt aufs Handy.</span></span></li>
      <li>${icon("lock", { size: 28 })}<span><span class="p-title">Nur lesen, nur für dich</span><span class="p-text">Kassensturz kann kein Geld bewegen. Deine Daten bleiben ${testInstance ? "in dieser Testversion" : "auf deinem Mac"}.</span></span></li>
    </ul>
  </div>`;
}

function welcomeFoot({ testInstance, hasData, demo }) {
  if (testInstance && demo) {
    return html`<button type="button" class="btn primary block" data-welcome="demo">Beispieldaten ansehen</button>
      <p class="footnote">Testversion: Bankverbindungen sind hier aus. Nach 15 Minuten ohne Nutzung wird alles zurückgesetzt.</p>`;
  }
  // OWN-01 (lead decision 2): on the owner's Mac there are no sample data – „Konto verbinden" or a plain „Später".
  if (!demo) {
    return html`<button type="button" class="btn primary block" data-welcome="connect">Konto verbinden</button>
      <button type="button" class="btn plain" data-welcome="later">Später</button>`;
  }
  return html`<button type="button" class="btn primary block" data-welcome="connect">Konto verbinden</button>
    <button type="button" class="btn plain" data-welcome="demo">${hasData ? "Weiter mit Beispieldaten" : "Erst mit Beispieldaten ansehen"}</button>`;
}

/**
 * Welcome sheet (§6.1): large, not dismissible, two choices. Resolves "connect" | "demo" | "later".
 * The caller navigates: "connect" → #/konten/verbinden, "demo" → #/start, "later" → stay.
 * Where the server allows no sample data (`demo_allowed` false, OWN-01) the second choice is „Später" ("later").
 * With replay: true both buttons only close it (nothing is loaded or navigated: resolves "later").
 */
export function showWelcome({ replay = false } = {}) {
  const testInstance = Boolean(shellState.test_instance);
  const hasData = Boolean(shellState.has_data);
  const demo = demoAllowed(shellState);
  const s = sheet("", welcomeContent(testInstance), {
    detent: "large",
    dismissible: false,
    foot: welcomeFoot({ testInstance, hasData, demo }),
    ariaLabel: "Willkommen bei Kassensturz",
    className: "welcome-sheet",
  });
  s.element.setAttribute("aria-labelledby", "welcome-title");
  s.element.removeAttribute("aria-label");
  let busyChoice = false;

  const swapToHomeScreen = () =>
    new Promise((resolve) => {
      mount(s.body, html`<div class="welcome-swap">${homeScreenContent()}</div>`);
      mount(s.foot, homeScreenFoot());
      s.element.setAttribute("aria-labelledby", "homescreen-title");
      s.body.scrollTop = 0;
      s.foot.addEventListener("click", (event) => {
        const button = event.target.closest("[data-hs]");
        if (button) resolve(button.dataset.hs);
      });
    });

  s.foot.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-welcome]");
    if (!button || busyChoice) return;
    busyChoice = true;
    const choice = button.dataset.welcome;
    if (replay) {
      s.close("later");
      return;
    }
    if (choice === "later") {
      await markSeen();
      s.close("later");
      return;
    }
    if (choice === "demo" && demo && !hasData && !testInstance) {
      button.setAttribute("aria-busy", "true");
      try {
        await api.post("/api/demo/load");
        shellState.demo = true;
        shellState.has_data = true;
      } catch {
        /* the Übersicht shows its own empty state with the same button */
      }
    }
    let result = testInstance || (choice === "demo" && !demo) ? "later" : choice;
    if (!testInstance && isIOSSafariNotInstalled()) {
      const step = await swapToHomeScreen();
      if (step === "now") result = "later";
    }
    await markSeen();
    s.close(result);
  });

  return s.done.then((value) => value || "later");
}
