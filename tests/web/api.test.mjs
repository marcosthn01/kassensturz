// Node tests for kassensturz/web/lib/api.js (security-model §3.7, §3.12; api-contract §1).
// Run: node --test tests/web/  (tests/test_web_shell.py runs them and skips without node).
import assert from "node:assert/strict";
import { test } from "node:test";

// ---- a small browser stand-in, set up before the module is imported

const windowListeners = {};
globalThis.window = { addEventListener: (type, fn) => ((windowListeners[type] ||= []).push(fn)) };

const calls = [];
let respond = () => ({ status: 200, body: "{}" });
globalThis.fetch = async (path, options = {}) => {
  calls.push({ path, method: options.method, headers: { ...(options.headers || {}) }, body: options.body, keepalive: options.keepalive, signal: options.signal });
  const answer = await respond(path, options);
  if (answer === "network") throw new TypeError("Failed to fetch");
  const { status = 200, body = "" } = answer;
  return { ok: status >= 200 && status < 300, status, text: async () => body };
};

const device = { cachesDeleted: [], local: 0, session: 0, unregistered: 0, unsubscribed: 0, replaced: [] };
function define(name, value) {
  Object.defineProperty(globalThis, name, { value, configurable: true, writable: true });
}
define("caches", { keys: async () => ["kassensturz-shell-v3", "alt"], delete: async (key) => device.cachesDeleted.push(key) });
define("localStorage", { clear: () => (device.local += 1) });
define("sessionStorage", { clear: () => (device.session += 1) });
define("navigator", {
  serviceWorker: {
    getRegistrations: async () => [{
      unregister: async () => (device.unregistered += 1),
      pushManager: { getSubscription: async () => ({ unsubscribe: async () => (device.unsubscribed += 1) }) },
    }],
  },
});
define("location", { replace: (url) => device.replaced.push(url) });

let clock = Date.now();
Date.now = () => clock;

const mod = await import("../../kassensturz/web/lib/api.js");
const { api, ApiError, onApi, setPasswordPrompt, setSessionActive, activityFor, ACTIVITY_WINDOW_MS, epoch } = mod;

const input = (type = "pointerdown", isTrusted = true) => (windowListeners[type] || []).forEach((fn) => fn({ type, isTrusted }));
const pending = (promise, ms = 30) => Promise.race([promise.then(() => "settled", () => "settled"), new Promise((r) => setTimeout(() => r("pending"), ms))]);
const json = (status, data) => ({ status, body: JSON.stringify(data) });
const last = () => calls[calls.length - 1];
const events = { login: [], locked: [], blocked: [], wipe: [], settings: [] };
for (const name of Object.keys(events)) onApi(name, (payload) => events[name].push(payload ?? null));

test("api.js", async (t) => {
  await t.test("input listeners exist for pointer, key, touch and wheel", () => {
    for (const type of ["pointerdown", "keydown", "touchstart", "wheel"]) assert.ok(windowListeners[type]?.length, type);
  });

  await t.test("no activity header without real input", async () => {
    setSessionActive(true); // the shell opens the session after login or unlock
    calls.length = 0;
    await api.get("/api/overview");
    assert.equal(last().headers["X-Kassensturz-Activity"], undefined);
    input("pointerdown", false); // a script-made event is no person
    await api.get("/api/overview");
    assert.equal(last().headers["X-Kassensturz-Activity"], undefined);
  });

  await t.test("the header follows a real input, only for a short window", async () => {
    clock += 120000;
    input("keydown");
    await api.get("/api/overview");
    assert.equal(last().headers["X-Kassensturz-Activity"], "1");
    clock += ACTIVITY_WINDOW_MS + 1;
    await api.get("/api/overview");
    assert.equal(last().headers["X-Kassensturz-Activity"], undefined);
  });

  await t.test("polling and passive requests never carry it, even right after input", async () => {
    input("touchstart");
    for (const path of ["/api/jobs", "/api/jobs/abc", "/api/jobs/abc/cancel", "/api/jobs?x=1", "/api/auth/state", "/api/health", "/api/push/check"]) {
      assert.equal(activityFor(path), false, path);
    }
    calls.length = 0;
    await api.get("/api/jobs/abc");
    await api.get("/api/auth/state");
    await api.post("/api/push/check", { endpoint: "x" });
    await api.get("/api/overview", { passive: true });
    assert.ok(calls.every((c) => c.headers["X-Kassensturz-Activity"] === undefined));
    assert.equal(activityFor("/api/jobsx"), true); // only the real job paths are passive
  });

  await t.test("CSRF header on every changing request, not on GET", async () => {
    calls.length = 0;
    await api.get("/api/overview");
    await api.post("/api/x", {});
    await api.patch("/api/x", {});
    await api.put("/api/x", {});
    await api.del("/api/x");
    assert.equal(calls[0].headers["X-Kassensturz"], undefined);
    assert.deepEqual(calls.slice(1).map((c) => c.headers["X-Kassensturz"]), ["1", "1", "1", "1"]);
  });

  await t.test("a session ping goes out once a minute while someone uses the app", async () => {
    setSessionActive(true);
    clock += 61000;
    calls.length = 0;
    input("wheel");
    await new Promise((r) => setTimeout(r, 5));
    assert.equal(calls.length, 1);
    assert.equal(calls[0].path, "/api/onboarding");
    assert.equal(calls[0].headers["X-Kassensturz-Activity"], "1");
    input("wheel");
    await new Promise((r) => setTimeout(r, 5));
    assert.equal(calls.length, 1, "not again within the minute");
    setSessionActive(false);
    clock += 61000;
    input("wheel");
    await new Promise((r) => setTimeout(r, 5));
    assert.equal(calls.length, 1, "no ping without an open session");
  });

  await t.test("without an open session only login, unlock, the Notfall-Sperre and logout go out", async () => {
    setSessionActive(false);
    calls.length = 0;
    // e.g. the note field of an open booking sheet fires „change" while the idle lock wipes the sheet
    for (const run of [() => api.patch("/api/transactions/648", { note: "x" }), () => api.get("/api/overview"), () => api.post("/api/sync-all"),
      () => api.del("/api/sessions/0123456789abcdef"), () => api.get("/api/authx")]) {
      assert.equal(await pending(run()), "pending", "never settles");
    }
    assert.equal(calls.length, 0, "nothing was sent");
    for (const run of [() => api.get("/api/auth/state"), () => api.post("/api/auth/unlock", {}), () => api.post("/api/auth/login", {}),
      () => api.post("/api/emergency/bank", {}), () => api.get("/api/onboarding", { outsideSession: true })]) {
      await run();
    }
    assert.deepEqual(calls.map((c) => c.path), ["/api/auth/state", "/api/auth/unlock", "/api/auth/login", "/api/emergency/bank", "/api/onboarding"]);
    setSessionActive(true);
  });

  await t.test("401 login, 401 locked, 503/423 blocked and an empty 403 raise shell events and never settle", async () => {
    const cases = [
      [json(401, { detail: "Bitte anmelden.", login: true }), "login"],
      [json(401, { detail: "gesperrt", locked: true }), "locked"],
      [json(503, { blocked: "filevault", detail: "FileVault: aus. Lösung: an." }), "blocked"],
      [json(423, { blocked: "remote_lock", detail: "Notfall-Sperre" }), "blocked"],
      [{ status: 403, body: "" }, "blocked"],
    ];
    for (const [answer, name] of cases) {
      const before = events[name].length;
      respond = () => answer;
      assert.equal(await pending(api.get("/api/overview")), "pending", name);
      assert.equal(events[name].length, before + 1, name);
    }
    assert.deepEqual(events.blocked.slice(-3).map((e) => e.reason), ["filevault", "remote_lock", "unreachable"]);
    assert.equal(events.blocked.at(-3).detail, "FileVault: aus. Lösung: an.");
    respond = () => ({ status: 200, body: "{}" });
  });

  await t.test("errors carry German text; foreign bodies are never shown", async () => {
    respond = () => json(400, { detail: "Ungültige Daten." });
    await assert.rejects(api.post("/api/x", {}), (e) => e instanceof ApiError && e.status === 400 && e.message === "Ungültige Daten.");
    respond = () => ({ status: 502, body: "<html>Bad Gateway from proxy</html>" });
    await assert.rejects(api.get("/api/x"), (e) => e.status === 502 && !e.message.includes("proxy") && e.message.includes("502"));
    respond = () => "network";
    await assert.rejects(api.get("/api/x"), (e) => e.status === 0 && e.offline && /Keine Verbindung/.test(e.message));
    respond = () => ({ status: 200, body: "{}" });
  });

  await t.test("step-up: one password sheet, then exactly one retry", async () => {
    let asked = 0;
    setPasswordPrompt(async ({ kind }) => {
      asked += 1;
      assert.equal(kind, "step_up");
      return true;
    });
    let n = 0;
    respond = (path) => (path === "/api/x" ? (n++ === 0 ? json(403, { step_up: true, detail: "Bitte bestätige das." }) : json(200, { ok: true })) : json(200, {}));
    calls.length = 0;
    assert.deepEqual(await api.post("/api/x", { a: 1 }), { ok: true });
    assert.equal(asked, 1);
    assert.deepEqual(calls.map((c) => c.path), ["/api/x", "/api/x"]);
    assert.equal(calls[1].body, JSON.stringify({ a: 1 }));

    // the retry also wants step-up: no third attempt, no second sheet
    respond = () => json(403, { step_up: true, detail: "Bitte bestätige das." });
    calls.length = 0;
    asked = 0;
    await assert.rejects(api.post("/api/x", {}), (e) => e.status === 403 && e.stepUp && !e.cancelled);
    assert.equal(calls.length, 2);
    assert.equal(asked, 1);

    // cancelled: no retry
    setPasswordPrompt(async () => false);
    calls.length = 0;
    await assert.rejects(api.post("/api/x", {}), (e) => e.cancelled && /Abgebrochen/.test(e.message));
    assert.equal(calls.length, 1);

    // stepUp: false hands the 403 to the caller
    let shown = false;
    setPasswordPrompt(async () => (shown = true));
    await assert.rejects(api.post("/api/x", {}, { stepUp: false }), (e) => e.stepUp);
    assert.equal(shown, false);
  });

  await t.test("a locked vault (423 locked) asks for the password and retries once", async () => {
    const kinds = [];
    setPasswordPrompt(async ({ kind }) => kinds.push(kind) > 0);
    let n = 0;
    respond = () => (n++ === 0 ? json(423, { locked: true, detail: "Tresor gesperrt." }) : json(200, { sent: 1 }));
    assert.deepEqual(await api.post("/api/push/test"), { sent: 1 });
    assert.deepEqual(kinds, ["vault"]);
    respond = () => ({ status: 200, body: "{}" });
  });

  await t.test("changing idle_lock_minutes tells the shell", async () => {
    await api.patch("/api/settings", { idle_lock_minutes: 3 });
    assert.deepEqual(events.settings.at(-1), { idle_lock_minutes: 3 });
  });

  await t.test("ending an epoch aborts what is in flight; late answers never settle", async () => {
    let release;
    respond = () => new Promise((r) => (release = r));
    const before = epoch();
    const request = api.get("/api/overview");
    mod.endEpoch();
    assert.equal(epoch(), before + 1);
    release({ status: 200, body: "{\"x\": 1}" });
    assert.equal(await pending(request), "pending");
    respond = () => ({ status: 200, body: "{}" });
  });

  await t.test("lockSession(): one passive POST /api/auth/lock that the wipe cannot abort and whose answer never surfaces", async () => {
    for (const answer of [json(200, { ok: true }), json(503, { blocked: "filevault", detail: "x" }), json(401, { detail: "Bitte anmelden.", login: true }),
      json(401, { locked: true }), "network"]) {
      input("keydown"); // right after a real input: still no activity header
      calls.length = 0;
      const before = { login: events.login.length, locked: events.locked.length, blocked: events.blocked.length };
      let release;
      respond = () => new Promise((r) => (release = r));
      assert.equal(mod.lockSession(), undefined, "nothing to await");
      mod.endEpoch(); // the wipe follows at once
      release(answer);
      await new Promise((r) => setTimeout(r, 10));
      assert.equal(calls.length, 1);
      const [call] = calls;
      assert.equal(call.path, "/api/auth/lock");
      assert.equal(call.method, "POST");
      assert.equal(call.headers["X-Kassensturz"], "1");
      assert.equal(call.headers["X-Kassensturz-Activity"], undefined);
      assert.equal(call.body, undefined);
      assert.equal(call.signal, undefined, "not abortable by the wipe");
      assert.equal(call.keepalive, true);
      assert.deepEqual({ login: events.login.length, locked: events.locked.length, blocked: events.blocked.length }, before, "no screen from its answer");
    }
    const real = globalThis.fetch;
    globalThis.fetch = () => {
      throw new TypeError("no network stack");
    };
    try {
      assert.doesNotThrow(() => mod.lockSession());
    } finally {
      globalThis.fetch = real;
    }
    respond = () => ({ status: 200, body: "{}" });
  });

  await t.test("ending another session does not wipe this device", async () => {
    setSessionActive(true); // the wipes above ended the session; the session list is a page of an open one
    respond = () => json(200, { ok: true, current: false });
    assert.deepEqual(await mod.endSession("0123456789abcdef"), { ok: true, current: false });
    assert.equal(device.replaced.length, 0);
    await assert.rejects(mod.endSession("../../x"), (e) => e.status === 404);
  });

  for (const [label, run] of [
    ["logout", () => mod.logout()],
    ["logout everywhere", () => mod.logoutEverywhere()],
    ["ending this session", () => mod.endSession("fedcba9876543210")],
    ["a plain POST /api/auth/logout", () => api.post("/api/auth/logout")],
  ]) {
    await t.test(`${label} wipes the device and reloads`, async () => {
      Object.assign(device, { cachesDeleted: [], local: 0, session: 0, unregistered: 0, unsubscribed: 0, replaced: [] });
      setSessionActive(true); // each of these starts from an open session (the one before wiped it)
      const wipes = events.wipe.length;
      respond = () => json(200, { ok: true, current: true, wallet: "rotated" });
      assert.equal(await pending(run(), 200), "pending");
      assert.ok(events.wipe.length > wipes, "wipe event");
      assert.deepEqual(device.cachesDeleted.sort(), ["alt", "kassensturz-shell-v3"]);
      assert.equal(device.local, 1);
      assert.equal(device.session, 1);
      assert.equal(device.unsubscribed, 1);
      assert.equal(device.unregistered, 1);
      assert.deepEqual(device.replaced, ["/"]);
    });
  }

  await t.test("logout with an ended session or in blocked mode still wipes the device", async () => {
    for (const answer of [json(401, { detail: "Bitte anmelden.", login: true }), json(503, { blocked: "filevault", detail: "x" })]) {
      Object.assign(device, { cachesDeleted: [], local: 0, session: 0, unregistered: 0, unsubscribed: 0, replaced: [] });
      const logins = events.login.length;
      const blocks = events.blocked.length;
      respond = () => answer;
      assert.equal(await pending(mod.logout(), 200), "pending");
      assert.equal(device.local, 1);
      assert.deepEqual(device.replaced, ["/"]);
      assert.equal(events.login.length, logins);
      assert.equal(events.blocked.length, blocks);
    }
  });

  await t.test("logout everywhere sends the wallet choice", async () => {
    respond = () => json(200, { ok: true });
    calls.length = 0;
    pending(mod.logoutEverywhere({ rotateWallet: false }));
    await new Promise((r) => setTimeout(r, 20));
    assert.equal(calls[0].body, JSON.stringify({ rotate_wallet: false }));
  });

  await t.test("logout without a connection wipes the device and locks the screen", async () => {
    Object.assign(device, { cachesDeleted: [], local: 0, session: 0, unregistered: 0, unsubscribed: 0, replaced: [] });
    const locks = events.locked.length;
    respond = () => "network";
    assert.equal(await pending(mod.logout(), 200), "pending");
    assert.equal(device.local, 1);
    assert.equal(device.replaced.length, 0, "no reload: the cookie is still there");
    assert.equal(events.locked.length, locks + 1);
    assert.match(events.locked.at(-1).detail, /nicht erreichbar/);
  });

  await t.test("the Notfall-Sperre wipes without reload and shows its result", async () => {
    Object.assign(device, { cachesDeleted: [], local: 0, session: 0, unregistered: 0, unsubscribed: 0, replaced: [] });
    const result = { steps: { bank: "not_revoked", sessions: "ended" }, bank_pending: true, since: "2026-12-01T10:00:00Z", detail: "Notfall-Sperre aktiv." };
    respond = () => json(200, result);
    assert.equal(await pending(mod.emergencyLock(), 200), "pending");
    assert.equal(device.local, 1);
    assert.equal(device.replaced.length, 0);
    const event = events.blocked.at(-1);
    assert.equal(event.reason, "remote_lock");
    assert.deepEqual(event.emergency, result);
  });
});

test("time limits: a Mac that never answers becomes the offline error (W05)", async () => {
  const { timeoutFor, TIMEOUTS, latestBuild } = mod;
  assert.equal(timeoutFor("GET", "/api/auth/state", undefined, { passive: true }), TIMEOUTS.passive);
  assert.equal(timeoutFor("GET", "/api/auth/state", undefined, {}), 8000);
  assert.equal(timeoutFor("GET", "/api/jobs/abc", undefined, {}), 8000);
  assert.equal(timeoutFor("GET", "/api/overview", undefined, { passive: true }), 8000);
  assert.equal(timeoutFor("GET", "/api/overview", undefined, {}), 20000);
  assert.equal(timeoutFor("POST", "/api/contracts", {}, {}), 20000);
  assert.equal(timeoutFor("POST", "/api/sync-all", {}, {}), 120000);
  assert.equal(timeoutFor("POST", "/api/connections/3/sync", {}, {}), 120000);
  assert.equal(timeoutFor("POST", "/api/import/csv", new FormData(), {}), 120000);
  assert.equal(timeoutFor("GET", "/api/overview", undefined, { timeout: 5000 }), 5000);

  // A request that hangs until its signal aborts, with a short limit for the test.
  setSessionActive(true);
  respond = (path, options) => new Promise((resolve, reject) => {
    options.signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
  });
  const before = epoch();
  const started = performance.now();
  const error = await api.get("/api/overview", { timeout: 60 }).then(() => null, (e) => e);
  assert.ok(error instanceof ApiError, String(error));
  assert.equal(error.offline, true);
  assert.equal(error.status, 0);
  assert.match(error.message, /Mac an und Tailscale/);
  assert.ok(performance.now() - started < 1000);
  assert.equal(epoch(), before, "a timeout is no wipe");

  // A wipe while a request hangs: the request never settles (no page code on a wiped screen).
  const hanging = api.get("/api/overview", { timeout: 60 });
  mod.endEpoch();
  assert.equal(await pending(hanging, 150), "pending");
  setSessionActive(true);

  // The update check reads the build id from the start page, with no-store, and never throws.
  respond = () => ({ status: 200, body: '<meta name="ks-build" content="2026-12-02.7">' });
  calls.length = 0;
  assert.equal(await latestBuild(), "2026-12-02.7");
  assert.equal(calls[0].path, "/");
  respond = () => "network";
  assert.equal(await latestBuild(), null);
  respond = () => ({ status: 200, body: "<html></html>" });
  assert.equal(await latestBuild(), null);
});
