// Browser test of the secure web shell in Chromium with the server's real CSP (security-model §3.6–§3.12).
// Started by tests/test_web_shell.py:  node tests/web/browser_shell.cjs <port> <password>
// Prints one JSON object {checks: {name: true|"reason"}, csp: [...], errors: [...]} and exits 0.
const { chromium } = require("playwright");

const [port, password] = process.argv.slice(2);
const base = `http://localhost:${port}`;
const checks = {};
const csp = [];
const errors = [];

function check(name, ok, detail = "") {
  checks[name] = ok ? true : detail || "nicht erfüllt";
}

const INIT = () => {
  window.__csp = [];
  document.addEventListener("securitypolicyviolation", (e) => window.__csp.push(`${e.violatedDirective} ${e.blockedURI}`));
  try {
    localStorage.setItem("ks-intro-seen", "1");
  } catch {
    /* ignore */
  }
};

async function newPage(browser, { clock = false } = {}) {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
  await context.addInitScript(INIT);
  const page = await context.newPage();
  if (clock) await page.clock.install();
  page.on("pageerror", (e) => errors.push(`pageerror: ${e.message}`));
  page.on("console", (m) => {
    if (m.type() === "error" && !/Failed to load resource/.test(m.text())) errors.push(`console: ${m.text()}`);
  });
  return { context, page };
}

async function collectCsp(page) {
  const found = await page.evaluate(() => window.__csp || []).catch(() => []);
  csp.push(...found);
}

async function login(page) {
  await page.goto(`${base}/#/start`);
  await page.waitForSelector("form[data-auth]");
  await page.fill("form[data-auth] input[name=password]", password);
  await page.click("form[data-auth] button[type=submit]");
  await page.waitForSelector("#view:not(.is-pending)");
  await page.waitForTimeout(800);
}

const json = (status, body) => ({ status, contentType: "application/json", body: JSON.stringify(body) });

(async () => {
  const browser = await chromium.launch();
  try {
    // 1. login form: Face ID / password-manager fields, no inline handlers
    let { context, page } = await newPage(browser);
    await page.goto(`${base}/`);
    await page.waitForSelector("form[data-auth]");
    const form = await page.evaluate(() => {
      const user = document.querySelector("form[data-auth] input[name=username]");
      const pass = document.querySelector("form[data-auth] input[name=password]");
      const inline = [...document.querySelectorAll("*")].flatMap((el) => [...el.attributes].filter((a) => /^on/i.test(a.name)).map((a) => a.name));
      return {
        user: user && { auto: user.autocomplete, value: user.value, type: user.type },
        pass: pass && { auto: pass.getAttribute("autocomplete"), type: pass.type },
        inline,
        scripts: [...document.scripts].map((s) => ({ src: s.getAttribute("src"), inline: s.textContent.trim().length })),
      };
    });
    check("login_username_field", form.user && form.user.auto === "username" && form.user.value === "kassensturz" && form.user.type === "text", JSON.stringify(form.user));
    check("login_password_field", form.pass && form.pass.auto === "current-password" && form.pass.type === "password", JSON.stringify(form.pass));
    check("no_inline_handlers_login", form.inline.length === 0, form.inline.join(","));
    check("only_external_module_scripts", form.scripts.every((s) => s.src && s.inline === 0), JSON.stringify(form.scripts));
    await collectCsp(page);
    await context.close();

    // 2. activity header, polling, step-up, foreign service worker, blocked screens
    ({ context, page } = await newPage(browser));
    const seen = [];
    page.on("request", (r) => {
      const path = new URL(r.url()).pathname;
      if (path.startsWith("/api/")) seen.push({ path, activity: r.headers()["x-kassensturz-activity"] || null });
    });
    await login(page);
    const inline = await page.evaluate(() => [...document.querySelectorAll("*")].flatMap((el) => [...el.attributes].filter((a) => /^on/i.test(a.name)).map((a) => a.name)));
    check("no_inline_handlers_shell", inline.length === 0, inline.join(","));

    let jobPolls = 0;
    await page.route("**/api/jobs/web-shell-test", (route) => {
      jobPolls += 1;
      route.fulfill(json(200, { id: "web-shell-test", title: "Test aktualisieren", status: jobPolls >= 3 ? "done" : "running", log: [], result: { buchungen_neu: 2 }, error: null, error_kind: null, finished_at: jobPolls >= 3 ? 1 : null }));
    });
    await page.keyboard.press("Shift"); // real input right before the polling starts
    const job = await page.evaluate(() => import("/lib/jobs.js").then((m) => m.followJob({ id: "web-shell-test", title: "Test aktualisieren" }, { quiet: true })));
    const polls = seen.filter((r) => r.path === "/api/jobs/web-shell-test");
    check("job_followed_to_the_end", job && job.status === "done" && polls.length >= 3, JSON.stringify(job));
    check("polling_never_sends_activity", polls.length > 0 && polls.every((r) => r.activity === null), JSON.stringify(polls));

    await page.keyboard.press("Shift");
    await page.evaluate(() => import("/lib/api.js").then((m) => m.api.get("/api/onboarding")));
    const userGet = seen.filter((r) => r.path === "/api/onboarding").at(-1);
    check("user_request_sends_activity", userGet && userGet.activity === "1", JSON.stringify(userGet));
    await page.waitForTimeout(3000);
    await page.evaluate(() => import("/lib/api.js").then((m) => m.api.get("/api/onboarding")));
    const lateGet = seen.filter((r) => r.path === "/api/onboarding").at(-1);
    check("no_activity_without_recent_input", lateGet && lateGet.activity === null, JSON.stringify(lateGet));
    const stateCalls = seen.filter((r) => r.path === "/api/auth/state");
    check("auth_state_never_sends_activity", stateCalls.length > 0 && stateCalls.every((r) => r.activity === null), JSON.stringify(stateCalls));

    // step-up: the shared sheet, the real /api/auth/confirm, exactly one retry
    let stepCalls = 0;
    await page.route("**/api/web-shell-step-up", (route) => {
      stepCalls += 1;
      route.fulfill(stepCalls === 1 ? json(403, { detail: "Bitte bestätige das mit deinem Passwort.", step_up: true }) : json(200, { ok: true, n: stepCalls }));
    });
    await page.evaluate(() => {
      window.__stepUp = "pending";
      import("/lib/api.js").then((m) => m.api.post("/api/web-shell-step-up")).then((r) => (window.__stepUp = r), (e) => (window.__stepUp = `error ${e.message}`));
    });
    await page.waitForSelector(".pw-sheet input[name=password]");
    const sheetFields = await page.evaluate(() => ({
      user: document.querySelector(".pw-sheet input[name=username]")?.autocomplete,
      pass: document.querySelector(".pw-sheet input[name=password]")?.getAttribute("autocomplete"),
    }));
    check("step_up_sheet_autofill", sheetFields.user === "username" && sheetFields.pass === "current-password", JSON.stringify(sheetFields));
    await page.fill(".pw-sheet input[name=password]", "sicher-falsch-1");
    await page.click(".pw-sheet .sheet-foot .btn.primary");
    await page.waitForSelector(".pw-sheet [data-error]:not([hidden])");
    check("step_up_wrong_password_stays", stepCalls === 1, `calls ${stepCalls}`);
    await page.fill(".pw-sheet input[name=password]", password);
    await page.click(".pw-sheet .sheet-foot .btn.primary");
    await page.waitForFunction(() => window.__stepUp !== "pending");
    const stepUp = await page.evaluate(() => window.__stepUp);
    check("step_up_retries_once", stepCalls === 2 && stepUp && stepUp.ok === true, `calls ${stepCalls}, result ${JSON.stringify(stepUp)}`);
    check("step_up_sheet_closed", await page.waitForSelector(".pw-sheet", { state: "detached", timeout: 3000 }).then(() => true, () => false));

    // a foreign service worker registration is removed on the next start
    const foreign = await page.evaluate(async () => {
      if (!("serviceWorker" in navigator)) return "unsupported";
      await navigator.serviceWorker.ready;
      await navigator.serviceWorker.register("/sw.js", { scope: "/lib/" });
      return (await navigator.serviceWorker.getRegistrations()).map((r) => r.scope);
    });
    await page.reload();
    await page.waitForSelector("#view:not(.is-pending)");
    await page.waitForTimeout(800);
    const scopes = await page.evaluate(async () => (await navigator.serviceWorker.getRegistrations()).map((r) => [r.scope, (r.active || r.waiting || r.installing)?.scriptURL]));
    check("foreign_service_worker_removed", Array.isArray(foreign) && foreign.length >= 2 && scopes.length === 1 && scopes[0][0] === `${base}/` && scopes[0][1] === `${base}/sw.js`, JSON.stringify({ foreign, scopes }));
    const cacheNames = await page.evaluate(() => caches.keys());
    // The cache name carries the build id (sw.js „kassensturz-shell-__KS_BUILD__", written by the server, W05).
    check("only_the_shell_cache", cacheNames.length <= 1 && cacheNames.every((n) => /^kassensturz-shell-[A-Za-z0-9._-]+$/.test(n)), JSON.stringify(cacheNames));
    const cached = await page.evaluate(async () => {
      const cache = await caches.open("kassensturz-shell-v3");
      return (await cache.keys()).map((r) => new URL(r.url).pathname);
    });
    check("cache_holds_no_api", cached.every((p) => !p.startsWith("/api/") && !p.startsWith("/pages/")), JSON.stringify(cached));
    await collectCsp(page);
    await context.close();

    // blocked screens
    for (const [reason, status, screen] of [["filevault", 503, "blocked-self_check"], ["migration", 503, "blocked-migration"], ["remote_lock", 423, "blocked-remote_lock"]]) {
      ({ context, page } = await newPage(browser));
      await page.route("**/api/auth/state", (r) => r.fulfill(json(200, { setup: true, logged_in: false, locked: false, blocked: reason, test_instance: false, demo_password: null })));
      await page.route("**/api/onboarding", (r) => r.fulfill(json(status, { blocked: reason, detail: "FileVault: Die Verschlüsselung ist aus. Lösung: FileVault einschalten." })));
      await page.goto(`${base}/`);
      const ok = await page.waitForSelector(`[data-screen=${screen}]`, { timeout: 5000 }).then(() => true, () => false);
      check(`blocked_screen_${reason}`, ok && !(await page.$("form[data-auth]")));
      await collectCsp(page);
      await context.close();
    }
    ({ context, page } = await newPage(browser));
    await page.route("**/api/auth/state", (r) => r.fulfill({ status: 403, body: "" }));
    await page.goto(`${base}/`);
    check("blocked_screen_network_gate", await page.waitForSelector("[data-screen=blocked-unreachable]", { timeout: 5000 }).then(() => true, () => false));
    await context.close();

    // OWN-18: „Am Mac ist etwas zu erledigen", and the check's name is not said twice („Tailnet Lock: Tailnet Lock ist aus.")
    ({ context, page } = await newPage(browser));
    await page.route("**/api/auth/state", (r) => r.fulfill(json(200, { setup: true, logged_in: false, locked: false, blocked: "tailnet_lock", test_instance: false, demo_password: null })));
    await page.route("**/api/onboarding", (r) => r.fulfill(json(503, { blocked: "tailnet_lock", detail: "Tailnet Lock: Tailnet Lock ist aus. Ohne Tailnet Lock zeigt Kassensturz keine Daten. Lösung: Tailnet Lock einschalten." })));
    await page.goto(`${base}/`);
    await page.waitForSelector("[data-screen=blocked-self_check]", { timeout: 5000 }).catch(() => {});
    await page.waitForTimeout(400);
    const lockScreen = await page.evaluate(() => ({
      title: document.querySelector(".gate-title")?.textContent.trim(), text: document.querySelector(".gate-text")?.textContent.trim(), doc: document.title,
    }));
    check("blocked_tailnet_lock_wording", lockScreen.title === "Am Mac ist etwas zu erledigen" && /^Tailnet Lock ist aus\./.test(lockScreen.text || "") && lockScreen.doc === "Kassensturz", JSON.stringify(lockScreen));
    await context.close();

    // OWN-08: the Mac that does not answer – the MacBook lid, power and Tailscale in one question, with a retry
    ({ context, page } = await newPage(browser));
    await page.route("**/api/auth/state", (r) => r.abort());
    await page.goto(`${base}/`);
    await page.waitForSelector("[data-screen=blocked-offline]", { timeout: 15000 }).catch(() => {});
    const offline = await page.evaluate(() => ({ text: document.querySelector(".gate-text")?.textContent.trim(), retry: Boolean(document.querySelector("[data-gate-retry]")) }));
    check("offline_names_the_macbook_lid", offline.text === "Kassensturz antwortet gerade nicht. Ist dein MacBook aufgeklappt, am Strom und wach, und ist Tailscale auf diesem Gerät an?" && offline.retry, JSON.stringify(offline));
    await context.close();

    // SW-08: Face ID autofill unlocks without an extra tap; typing key by key never sends by itself
    ({ context, page } = await newPage(browser));
    await login(page);
    await page.evaluate(() => fetch("/api/auth/lock", { method: "POST", headers: { "X-Kassensturz": "1" } }));
    await page.reload();
    await page.waitForSelector("[data-screen=lock] input[name=password]", { timeout: 8000 });
    const sent = [];
    page.on("request", (r) => {
      if (new URL(r.url()).pathname === "/api/auth/unlock") sent.push(r.method());
    });
    await page.click("[data-screen=lock] input[name=password]");
    await page.keyboard.type("falsch-aber-lang-genug", { delay: 15 });
    await page.waitForTimeout(600);
    const typedSent = sent.length;
    await page.fill("[data-screen=lock] input[name=password]", "");
    await page.evaluate((pw) => {
      const input = document.querySelector("[data-screen=lock] input[name=password]");
      input.value = pw;
      input.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertReplacementText" }));
    }, password);
    const unlocked = await page.waitForSelector("#view:not(.is-pending)", { timeout: 8000 }).then(() => true, () => false);
    check("autofill_unlocks_without_a_tap", typedSent === 0 && unlocked && sent.length === 1, JSON.stringify({ typedSent, sent, unlocked }));
    // after a failed autofill nothing is sent by itself again until the field was emptied
    await page.evaluate(() => fetch("/api/auth/lock", { method: "POST", headers: { "X-Kassensturz": "1" } }));
    await page.reload();
    await page.waitForSelector("[data-screen=lock] input[name=password]", { timeout: 8000 });
    sent.length = 0;
    const fill = (value, inputType) => page.evaluate(([v, t]) => {
      const input = document.querySelector("[data-screen=lock] input[name=password]");
      input.value = v;
      input.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: t }));
    }, [value, inputType]);
    await fill("ganz-falsches-passwort", "insertReplacementText");
    await page.waitForSelector("[data-screen=lock] [data-error]:not([hidden])", { timeout: 8000 }).catch(() => {});
    await page.waitForTimeout(300);
    await fill("noch-ein-falsches-pw", "insertReplacementText"); // not emptied in between: no second request
    await page.waitForTimeout(800);
    const afterFail = sent.length;
    await fill("", "deleteContentBackward");
    await fill(password, "insertReplacementText");
    const again = await page.waitForSelector("#view:not(.is-pending)", { timeout: 8000 }).then(() => true, () => false);
    check("autofill_waits_after_a_failure", afterFail === 1 && again && sent.length === 2, JSON.stringify({ afterFail, again, sent }));
    await collectCsp(page);
    await context.close();

    // 3. idle lock with the privacy cover: wipe first, then the lock screen; unlock again
    ({ context, page } = await newPage(browser, { clock: true }));
    await login(page);
    const lockCalls = [];
    page.on("request", (request) => {
      if (new URL(request.url()).pathname === "/api/auth/lock") lockCalls.push({ method: request.method(), headers: request.headers(), body: request.postData() });
    });
    const before = await page.evaluate(() => document.querySelectorAll("#view").length);
    await page.evaluate(() => {
      Object.defineProperty(document, "visibilityState", { value: "hidden", configurable: true });
      document.dispatchEvent(new Event("visibilitychange"));
    });
    // The cover exists from the start and is only shown by a class (W08): nothing is built at that moment.
    const covered = await page.evaluate(() => {
      const cover = document.querySelector(".privacy-cover");
      const style = cover && getComputedStyle(cover);
      return Boolean(cover) && style.position === "fixed" && Number(style.zIndex) > 1000000 && style.display !== "none";
    });
    check("privacy_cover_when_hidden", covered);
    await page.evaluate(() => {
      Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
      document.dispatchEvent(new Event("visibilitychange"));
    });
    const coverShown = () => page.evaluate(() => {
      const cover = document.querySelector(".privacy-cover");
      return Boolean(cover) && getComputedStyle(cover).display !== "none";
    });
    check("privacy_cover_removed_when_back", !(await coverShown()) && (await page.$("#view")) !== null);
    // A window blur (app switcher, Notification Center) shows it in the same frame, focus hides it; no
    // element is created at that moment and nothing is wiped.
    const blurred = await page.evaluate(() => {
      const before = document.querySelectorAll(".privacy-cover").length;
      let added = 0;
      const watcher = new MutationObserver((records) => records.forEach((r) => (added += r.addedNodes.length)));
      watcher.observe(document.body, { childList: true });
      window.dispatchEvent(new Event("blur"));
      const shown = getComputedStyle(document.querySelector(".privacy-cover")).display !== "none";
      const records = watcher.takeRecords();
      records.forEach((r) => (added += r.addedNodes.length));
      watcher.disconnect();
      const view = Boolean(document.getElementById("view"));
      window.dispatchEvent(new Event("focus"));
      const hidden = getComputedStyle(document.querySelector(".privacy-cover")).display === "none";
      return { before, shown, added, view, hidden, count: document.querySelectorAll(".privacy-cover").length };
    });
    check("privacy_cover_on_blur_same_frame", blurred.before === 1 && blurred.shown && blurred.added === 0 && blurred.view && blurred.hidden && blurred.count === 1, JSON.stringify(blurred));

    await page.clock.fastForward("04:30");
    check("no_lock_before_the_time", (await page.$("[data-screen=lock]")) === null && (await page.$("#view")) !== null);
    await page.clock.fastForward("00:40");
    const locked = await page.waitForSelector("[data-screen=lock]", { timeout: 5000 }).then(() => true, () => false);
    const after = await page.evaluate(() => ({
      views: document.querySelectorAll("#view, .page, .tabbar, .sidebar, .overlay, .action-overlay, .popover, .toast").length,
      text: document.getElementById("app").innerText,
    }));
    check("idle_lock_wipes_view", before === 1 && locked && after.views === 0 && !/€|Übersicht|Buchungen/.test(after.text), JSON.stringify(after));
    // RT3-03: nothing readable survives the wipe – not the page title either
    check("idle_wipe_resets_the_title", (await page.title()) === "Kassensturz", await page.title());
    // The client's idle wipe also locks the server session at once (POST /api/auth/lock, passive, no body).
    await page.waitForTimeout(300);
    const lockCall = lockCalls[0];
    check("idle_lock_locks_server_session_request", lockCalls.length === 1 && lockCall.method === "POST" && lockCall.headers["x-kassensturz"] === "1"
      && lockCall.headers["x-kassensturz-activity"] === undefined && !lockCall.body, JSON.stringify(lockCalls));
    const serverSide = await page.evaluate(() => fetch("/api/overview", { credentials: "same-origin" }).then(async (r) => ({ status: r.status, body: await r.json().catch(() => null) })));
    check("idle_lock_locks_server_session", serverSide.status === 401 && serverSide.body?.locked === true, JSON.stringify(serverSide));
    await page.fill("[data-screen=lock] input[name=password]", password);
    await page.click("[data-screen=lock] button[type=submit]");
    check("unlock_brings_the_app_back", await page.waitForSelector("#view:not(.is-pending)", { timeout: 8000 }).then(() => true, () => false));
    await page.waitForTimeout(500);

    // the idle-lock wipe of an open booking sheet with a typed note sends nothing but the lock (W34)
    const txId = await page.evaluate(async () => ((await (await fetch("/api/transactions?limit=1", { credentials: "same-origin" })).json()).items || [])[0]?.id);
    await page.evaluate((id) => { location.hash = `#/buchungen?tx=${id}`; }, txId);
    const noteField = await page.waitForSelector(".tx-sheet input[name=note]", { timeout: 8000 }).catch(() => null);
    const sentAfter = [];
    if (noteField) {
      await noteField.click();
      await page.keyboard.type("nicht senden");
      page.on("request", (request) => {
        if (request.method() !== "GET") sentAfter.push(`${request.method()} ${new URL(request.url()).pathname}`);
      });
      await page.clock.fastForward("05:10");
      await page.waitForSelector("[data-screen=lock]", { timeout: 5000 }).catch(() => {});
      await page.waitForTimeout(400);
    }
    check("idle_lock_wipe_sends_no_pending_write", Boolean(noteField) && sentAfter.length >= 1 && sentAfter.every((r) => r === "POST /api/auth/lock"), JSON.stringify(sentAfter));
    await page.fill("[data-screen=lock] input[name=password]", password);
    await page.click("[data-screen=lock] button[type=submit]");
    await page.waitForSelector("#view:not(.is-pending)", { timeout: 8000 }).catch(() => {});
    await page.waitForTimeout(500);

    // a hidden app that comes back after the idle time: wiped before the cover goes away
    await page.evaluate(() => {
      Object.defineProperty(document, "visibilityState", { value: "hidden", configurable: true });
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await page.clock.fastForward("06:00");
    await page.evaluate(() => {
      Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
      document.dispatchEvent(new Event("visibilitychange"));
    });
    const resumed = await page.evaluate(() => ({ lock: Boolean(document.querySelector("[data-screen=lock]")), view: document.querySelectorAll("#view, .page").length, cover: getComputedStyle(document.querySelector(".privacy-cover")).display !== "none" }));
    check("resume_after_idle_shows_lock", resumed.lock && resumed.view === 0 && !resumed.cover, JSON.stringify(resumed));
    await collectCsp(page);
    await context.close();

    // 4. logout wipes the device
    ({ context, page } = await newPage(browser));
    await login(page);
    await page.evaluate(() => {
      localStorage.setItem("ks-theme", "dark");
      sessionStorage.setItem("x", "1");
    });
    await page.evaluate(() => {
      import("/lib/api.js").then((m) => m.logout());
    });
    await page.waitForSelector("form[data-auth]:not([data-unlock])", { timeout: 10000 });
    const wiped = await page.evaluate(async () => ({
      theme: localStorage.getItem("ks-theme"),
      intro: localStorage.getItem("ks-intro-seen"), // set again by the test's init script after the reload
      session: sessionStorage.length,
      hash: location.hash,
      state: await (await fetch("/api/auth/state")).json(),
    }));
    check("logout_wipes_storage", wiped.theme === null && wiped.session === 0, JSON.stringify(wiped));
    check("logout_ends_the_session", wiped.state.logged_in === false, JSON.stringify(wiped.state));
    await collectCsp(page);
    await context.close();

    // 5. navigation: title and focus per route, focus kept across a refresh (W10)
    ({ context, page } = await newPage(browser));
    await login(page);
    const titles = [];
    titles.push(await page.title());
    await page.click(".tabbar a[data-nav=vertraege]");
    await page.waitForFunction(() => /^Verträge – Kassensturz$/.test(document.title), null, { timeout: 8000 }).catch(() => {});
    const afterTab = await page.evaluate(() => ({ title: document.title, active: document.activeElement?.closest?.(".tabbar") ? "tabbar" : document.activeElement?.tagName }));
    titles.push(afterTab.title);
    check("navigation_tab_keeps_focus_and_sets_title", afterTab.title === "Verträge – Kassensturz" && afterTab.active === "tabbar", JSON.stringify(afterTab));
    await page.click("#view .vt-list-group a.item");
    await page.waitForSelector("#view .navbar.detail .back-btn", { timeout: 8000 }).catch(() => {});
    await page.waitForTimeout(500);
    const afterRow = await page.evaluate(() => ({ title: document.title, active: document.activeElement?.matches?.(".back-btn") ? "back" : `${document.activeElement?.tagName}.${document.activeElement?.className}` }));
    check("navigation_row_focuses_back_button", afterRow.active === "back" && / – Kassensturz$/.test(afterRow.title) && afterRow.title !== afterTab.title, JSON.stringify(afterRow));
    await page.evaluate(() => { location.hash = "#/einstellungen"; });
    await page.waitForSelector("#view [data-action=ms-theme]", { timeout: 8000 }).catch(() => {});
    await page.waitForTimeout(400);
    const refreshed = await page.evaluate(async () => {
      document.querySelector("#view [data-action=ms-theme]")?.focus();
      const { app } = await import("/app.js");
      await app.refresh();
      await new Promise((r) => setTimeout(r, 300));
      const active = document.activeElement;
      return { action: active?.getAttribute?.("data-action") || active?.tagName, fresh: active?.isConnected, title: document.title };
    });
    check("refresh_keeps_the_focused_control", refreshed.action === "ms-theme" && refreshed.fresh, JSON.stringify(refreshed));
    check("title_follows_the_page", refreshed.title === "Einstellungen – Kassensturz", JSON.stringify(refreshed));

    // a page module that cannot be loaded: never „Seite nicht gefunden" (W05)
    // (a module no other page imports, and not loaded before in this tab)
    await page.route("**/pages/mitteilungen.js", (route) => route.abort());
    await page.evaluate(() => { location.hash = "#/einstellungen/mitteilungen"; });
    await page.waitForFunction(() => /ließ sich nicht laden|Keine Verbindung/.test(document.getElementById("view")?.innerText || ""), null, { timeout: 15000 }).catch(() => {});
    const failed = await page.evaluate(() => document.getElementById("view")?.innerText || "");
    check("module_failure_is_no_404", /Diese Seite ließ sich nicht laden\./.test(failed) && !/Seite nicht gefunden/.test(failed) && /Neu laden/.test(failed), failed.slice(0, 200));
    await page.unroute("**/pages/mitteilungen.js");

    // a slow page module: after 300 ms a centred spinner, never an empty view (W05)
    await page.route("**/pages/rueckblick.js", async (route) => {
      await new Promise((r) => setTimeout(r, 1500));
      await route.continue();
    });
    await page.evaluate(() => { location.hash = "#/ausgaben/rueckblick/2026-11"; });
    await page.waitForTimeout(800);
    const pending = await page.evaluate(() => ({ spinner: Boolean(document.querySelector("#view [data-view-loading] .spinner")), text: (document.getElementById("view")?.innerText || "").trim().length }));
    check("slow_page_shows_a_spinner", pending.spinner, JSON.stringify(pending));
    await page.waitForSelector("#view h1", { timeout: 10000 }).catch(() => {});
    check("spinner_goes_when_the_page_is_there", !(await page.$("#view [data-view-loading]")));
    await collectCsp(page);
    await context.close();
  } catch (error) {
    errors.push(`script: ${error && error.stack ? error.stack : error}`);
  } finally {
    await browser.close();
  }
  process.stdout.write(JSON.stringify({ checks, csp, errors }));
})();
