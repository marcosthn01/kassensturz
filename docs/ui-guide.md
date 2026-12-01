# UI guide (for whoever builds or changes a page)

Kassensturz's web app is plain ES modules, no build step, no framework. Source: `kassensturz/web/`.
German UI, informal „du". Money from the API is always **integer cents**. The design is
`docs/design-spec.md` („Klartext"); this guide is the practical contract of the shared code (§4.29)
and wins over older notes. Security rules come from `docs/security-model.md` and win over both.

## 1. Files and who edits them

| File | What it is | Owner |
|---|---|---|
| `index.html`, `manifest.webmanifest`, icons | page shell, theme colours, app icon | foundation |
| `styles.css` | tokens (§3.1), every shared component (§4), legacy mapping (§4.30) | foundation |
| `lib/dom.js` | templates, icons, page header, hero, rows, controls, sheets, menus, toasts | foundation |
| `lib/charts.js` | line chart, emphasis columns, meters, ranked bars, table view | foundation |
| `lib/format.js` | money, dates, percentages (German rules of §1.5) | foundation |
| `lib/shared.js` | booking rows, booking sheet, pickers, attention rows, account menu | foundation |
| `lib/onboarding.js` | welcome sheet, home-screen help | foundation |
| `app.js` | secure shell (login, lock, blocked screens, privacy cover, idle wipe, password sheet), router, navigation, page lifetime; exports `app`, `setTheme`, `themeValue`, `EMERGENCY_STEPS`, `EMERGENCY_STEP_ORDER`, `emergencyStepItems` (§4b) | F2 |
| `lib/api.js`, `lib/jobs.js`, `lib/push.js`, `sw.js` | API client and protective actions, jobs, push, service worker (§4a) | F2 |
| `pages/<name>.js` + `pages/<name>.css` | one page package each (design-spec §8.1) | page agents |

If a shared helper is missing or buggy, **do not edit it**: work around it in your page and name the
needed change in your report.

## 2. Page module contract

```js
export const css = "start";   // stylesheet: a name in pages/ ("start" -> pages/start.css), or true = pages/<module>.css
export const shell = 2;       // REQUIRED for rebuilt pages: you get the new route shape, no legacy shims
export async function render(view, route, app) {
  // view  : the .page element to fill (mount(view, html`…`)); it is laid out but invisible until
  //         render resolves (or 300 ms pass), so charts can measure their width.
  // route : {name, parts, path, query, hash, tab, params: {id, month, section}, parent: {label, href} | null}
  //         e.g. #/ausgaben/kategorie/12?p=-1 -> parts ["ausgaben","kategorie","12"], params.id "12"
  // app   : navigate(hash, {replace}), refresh() (keeps scroll, re-reads app.state), setQuery(obj),
  //         back(), closeModal(), state {demo, test_instance, has_data, intro_seen}
  //         (refresh/setQuery do nothing while the lock, login or a blocked screen shows)
  return () => {};             // optional cleanup (timers, observers, window listeners)
}
```

- **Cleanup**: the shell runs the function you return **exactly once, when your view has left the screen**:
  when the next page (or a refresh of yours) is swapped in, when a newer navigation wins before your page
  was ever shown, and on every wipe (idle lock, login, blocked screen, logout). It never runs while your
  view is on screen or still being prepared – also not under view transitions, with fast double taps,
  skipped transitions or browsers without view transitions. If your page was put on screen by the 300 ms
  timer and left before `render` resolved, the cleanup runs as soon as `render` resolves. Pages need no
  guards (`.is-pending` checks, `view.id` checks) around their cleanup.

- Keep page data inside `render()` (closures, the DOM). The shell wipes the view and calls your cleanup
  on every idle lock, login, blocked screen and logout. A module that must keep something outside
  `render()` clears it on `onApi("wipe", fn)` (§4a).
- A request that ends in the lock, login or blocked screen **never settles**: code after its `await` does
  not run on a wiped screen. Do not build timeouts around API calls to "rescue" that.

- Routes, parents and redirects are design-spec §2.3/§2.4 (in `app.js`). A route whose module does not
  exist yet shows „Seite nicht gefunden" – create `pages/<module>.js` and it works.
- **`shell = 2`**: without it, `app.js` treats the module as an old page: it rewrites
  `einstellungen/berechnung` to the old parts `["mehr","einstellungen"]`, adds a gear (or „Fertig") to an
  old `.page-head` and widens the page to 1080 px. Rebuilt pages export `shell = 2` and call `pageHeader`.
- Wide desktop layouts: `view.classList.add("wide")` (max 1080 px at ≥ 1000 px). Detail pages get their
  top padding automatically (the shell sees the `.navbar.detail` from `pageHeader({back})`).
- Deep links into sheets (`?tx=ID`, `?edit=`, `?new=1`): open the sheet after your first render.
- `app.refresh()` re-renders into a hidden element and swaps it in when your `render` resolves (the old
  view fades to 50 % after 150 ms). Do not show a skeleton for refreshes.

## 3. Rules every page follows

- **Tokens only.** No hex colours, no `font-size` in px for text (`grep -E "#[0-9a-fA-F]{3,8}" pages/<yours>.css`
  must find nothing). Text uses `font: var(--t-…)` + `letter-spacing: var(--ls-…)` or a `.t-*` class.
  The legacy aliases of design-spec §3.5 (`--accent`, `--line`, `--gap`, `--radius`, `--page`, `--positive`, …)
  are **removed**: they no longer resolve.
- **Text colours**: `--ink`, `--ink-2`, `--ink-3`, `--tint`, `--money-in`, `--money-alert`, `--*-text`,
  `--ink-inverse`, `--acct-ink*`. Never a series colour as text. Tint only means „tap here".
- **44 × 44** for every target: use the shared classes (they carry `::after` hit areas).
- **One `.btn.primary` per screen or sheet**, low on the screen or in `.sheet-foot`.
- Amounts in rows and tables: `tabular-nums`, `nowrap`; hero and tile values proportional.
  Income green with „+", expenses in ink, red only below zero or over budget.
- No horizontal page scroll at 390 px (only `.chips` and `.table-scroll` scroll sideways).
- **CSP** (security-model §3.8): no inline `on…=` handlers, no inline `<script>`, nothing from other
  servers. `style="…"` attributes are allowed. Build markup with `` html`…` `` (escapes); use `raw()`
  only for markup you built yourself. Third-party text (merchants, purpose, hint subjects) is data:
  never in a sentence that reads like a system message; the purpose is shown as „Text des Absenders".
- **Storage** (security-model §3.12): `localStorage` holds only `ks-theme` (`ks-intro-seen` is only *read*,
  for screenshot scripts). No deep link is stored: the address stays in the URL during login and unlock.
  No IndexedDB, no `caches.open` outside `sw.js`, no `document.cookie`. Pages store nothing; per-session
  UI state may use `sessionStorage` (wrapped in try/catch; wiped at logout). A test enforces this
  (`tests/test_web_shell.py`).
- **Network**: only through `lib/api.js` (`api.get/post/…`). No `fetch()` in pages, no absolute URLs that
  load anything. Links to other websites are navigations and allowed where the spec wants them.
- **Raw HTML**: every `raw(…)` with a non-constant argument and every `innerHTML`/`insertAdjacentHTML`
  line is pinned by hash in `tests/test_web_shell.py`. A page should need none: use `` html`…` `` and
  `mount()`. If you really need one, report it; the lead reviews and pins it.
- German copy exactly as in the design spec; no English UI words.

## 4. Helpers (`lib/dom.js`)

Unchanged: `html`, `raw`, `esc`, `mount`, `on(root, type, selector, fn)`, `$`, `$$`, `formData(form)`.

| Helper | Returns / does |
|---|---|
| `icon(name, {size, filled, cls, stroke})` | inline SVG; unknown names → `dots`; `ICON_NAMES` lists all (§4.27 set + category glyphs, old aliases work) |
| `CHEVRON`, `LOGO` | 9 × 15 row chevron (rows that open a page); the app mark on `--tint-fill` |
| `pageHeader({title, subtitle, actions, settings = true, back, inline, modal, attention})` | navbar + title row + subtitle + demo pill + sentinel (§4.4). `subtitle`: string or `{key, explain, context}` (adaptive). `actions: [{icon, label, href \| action}]` (round buttons, `data-action`). Gear added on root pages; `back: {label, href}` makes a detail page; `modal: true` = Einstellungen root with „Fertig" |
| `setAttention(count)`, `gearLabel(count)` | gear dot + aria-label for connections that need the owner (Übersicht/Konten call it, or pass `attention` to `pageHeader`). Label: „Einstellungen – 1 Bankverbindung braucht deine Aufmerksamkeit" (fits `auth_needed`, `error` and `setup`) |
| `hero({label, cents \| whole, size: "lg"\|"md", status: {tone, text, extra}, delta: {dir, good, text}, explain, link: {label, action \| href}, valueLabel, id})` | the one number (§4.5). Cents at half size in `--ink-2`; negative values red; `link.action` → `data-action` |
| `setHeroExplain(root, text \| null)` | temporary explain text while scrubbing; `null` restores |
| `section({title, link: {label, href}, count, body, foot, id, cls})` | `.section` with head and footer |
| `group(rows, {footer, tag, cls})` | inset grouped list |
| `row({lead, title, titleGlyph, meta, amount, amountTone, end, endMeta, href, action, data, chevron, kind, value, cls, label})` | `.item`: `<a>` with `href`, `<button data-action>` with `action`, else `<div>`. `amount` = cents (signed, income green) or text; `kind`: `data`\|`setting`\|`plain`\|`danger`; chevron defaults to on for `href` |
| `avatar(groupKey, icon, {size: 29\|36\|56})` (compat `avatar(g, i, true)`) | tinted category squircle |
| `monogram("DKB", {size})`, `iconTile(name, {tint, tone})`, `dateTile(iso)`, `statusDot(tone)` | row leads |
| `tag(tone, text, iconName)` | `good`\|`warning`\|`critical`\|`neutral`\|`shared`, glyph + word |
| `disclosure({title, lead, meta, amount, body, open, id})` | disclosure row + collapsible body |
| `segmented({name, options: [{value, label}], value, label, fit})` | emits bubbling `change` CustomEvent (`event.detail.value`) on `[data-seg=name]`; ←/→ work. `fit: true`: the labels shrink (to 11 px at most, like iOS) so the longest one fits its segment instead of ending in „…" (sidebar „Darstellung", settings cells); the control must take its width from its container (block, grid cell, stretched flex item). `--seg-fs` caps the size (default 15 px) |
| `chips(items, {name, radio, label, wrap})` | items `{label, value, active, menu, removable}`; radio chips emit `change` on `[data-chips=name]`. A chip's `<span>` label is inline-flex with a 6 px gap (glyph + word). Removable chips (active filters) are calm: fill background, ink text, ✕ in `--ink-2`; the label is `button.chip-main[data-value]` (≥ 44 px wide), the ✕ `button.chip-x[data-remove=value]` (44 × 44) |
| `menu(anchorEl, [{value, label, checked, danger, separatorBefore}], {label})` | popover → Promise<value \| undefined>. Inside a sheet it lies above the topmost sheet (and below toasts), so it can be used in sheets |
| `switchRow({name, label, help, checked, disabled})`, `amountInput(name, cents, {label})`, `searchField({name, placeholder, value, cancel})` | form pieces (§4.19); the search field has clear + phone „Abbrechen" built in. The field sits in a `label.search-hit` that is a 44 px target (no band needed around it), the ✕ is 44 × 44 |
| `sheet(title, content, {detent = "auto", lead, trail, foot, onClose, wide, dismissible, className, ariaLabel})` | → `{element, body, foot, close(value), done, setTitle, setDetent, markClean, markDirty}`. `lead`/`trail` = `{label, action(sheetApi) \| "close", strong, disabled}`; no trail = close circle. With a `lead`, edits make an overlay tap ask „Änderungen verwerfen?". Old content keeps working: `[data-close]` closes, `.sheet-actions` is styled. The grabber is a 44 × 44 target (sheet edge into the middle of the title row; lead/trail buttons stay on top); lead and trail keep their width and a long title ends in „…" (also at 130 % text) – pages need no head or grabber rules |
| `actionSheet({title, message, actions: [{label, value, danger, bold}], cancel})` | → Promise<value \| undefined>; desktop: centred alert |
| `confirmDialog(title, text, {confirm, danger})` | → Promise<boolean> (compat) |
| `toast(message, {error, action: {label, onClick}, timeout})`, `showError(error)` | glass toast, at most 2 |
| `busy(button, asyncFn)` | spinner replaces the leading glyph, width locked, `aria-busy` |
| `copyText(text, {message = "Kopiert.", error = COPY_FAILED})` | clipboard (fallback: `execCommand`) → Promise<boolean>: `true` only when it was copied, never a success toast when it was not. Toasts `message` on success and `error` (an error toast) on failure; `null` leaves the toast to you. Call it from a tap |
| `emptyState({icon, title, text, action})` | `action` = markup or `{label, href \| action, primary}`; compat positional form |
| `skeleton("list" \| "hero" \| "start" \| n)` | whole-page shapes; a number = only n rows (inside a page) |

Class rules that pages no longer repeat: `.section-link` is ≥ 44 px wide (short „Alle"); `.item.date-lead`
rows are 60 px (8 px padding); in `.item.setting` the title keeps its width and a long `.value` gives way
first (ellipsis); callout links are underlined only when they are not `.btn`; `.chips` snap at the gutter
(`scroll-padding-inline`); `.chart-captions` with one caption uses the whole line; `.item.current` is gone.

## 4a. API client, security helpers, jobs and push (F2)

The shell enforces security-model §3.6–§3.12 for every page. Pages only use these helpers.

### `lib/api.js`

```js
import { api, qs, ApiError, onApi, confirmPassword, logout, logoutEverywhere, endSession, emergencyLock } from "../lib/api.js";
```

| Helper | Does |
|---|---|
| `api.get(path, opts)`, `api.post(path, body, opts)`, `api.patch(…)`, `api.put(…)`, `api.del(path, opts)`, `api.upload(path, formData, opts)` | → Promise of the parsed JSON (or `null`). Adds `X-Kassensturz: 1` to every non-GET. Adds `X-Kassensturz-Activity: 1` only if a real (trusted) tap, key, touch or wheel happened in the last 2.5 s, and never on `/api/jobs*`, `/api/auth/state`, `/api/health`, `/api/push/check` |
| `opts.passive: true` | for anything the person did not start: timers, auto-refresh, prefetch, polling. Never sends the activity header |
| `opts.stepUp: false` | hand 403 `{step_up}` / 423 `{locked}` to you as an `ApiError` instead of the password sheet |
| `opts.confirmText` | the sentence the password sheet shows for this action („Neue Geräte für Mitteilungen bestätigst du mit deinem Passwort.") |
| `ApiError` | `{message (German, show as is), status, data, offline, cancelled, stepUp}`. `status 0` + `offline`: no connection. `cancelled`: the person closed the password sheet, nothing changed (show nothing, or the message) |
| `qs(params)` | query string, skips empty values |
| `onApi("wipe", fn)` → unsubscribe | only for module-level caches outside `render()`: clear them in `fn` |
| `confirmPassword({text})` → Promise<boolean> | opens the shared „Mit Passwort bestätigen" sheet (POST `/api/auth/confirm`, Face ID autofill). Rarely needed: see step-up below |
| `logout()` | „Abmelden": ends the session, wipes the device, reloads. If the Mac is unreachable: wipes the device and shows the lock screen with an explanation (the cookie can only be removed by the server) |
| `logoutEverywhere({rotateWallet = true})` | „Überall abmelden" (checkbox „Apple-Pay-Link erneuern", default on). Wipes this device and reloads |
| `endSession(id)` | „Abmelden" in the session list (id: 16 hex). For this browser's own session (`current: true`) the device is wiped and reloads; otherwise resolves `{ok, current: false}` |
| `emergencyLock()` | Notfall-Sperre (no step-up; ask with `actionSheet` first). On success the device is wiped and the shell shows the full-screen result with every step and, when the bank step failed, the password form for `POST /api/emergency/bank`. The promise never settles |

What happens by itself (do not build it again in a page):
- **Step-up**: a request answered 403 `{step_up: true}` opens the password sheet; after the password is
  confirmed the same request is retried **exactly once**. Concurrent requests share one sheet. Wrong
  password: the sheet says „Das Passwort stimmt nicht." and stays. A **locked vault** (423 `{locked}`, e.g.
  sync, test push) opens the same sheet titled „Passwort nötig" and also retries once.
- **401 `{login}`** → login screen; **401 `{locked}`** → wipe, lock screen; **503/423 `{blocked}`** and an
  **empty 403** (network gate) → wipe, full-screen explanation. The request never settles.
- **Logout and wipe**: also a plain `api.post("/api/auth/logout")`, `api.post("/api/logout-everywhere")`,
  `api.del("/api/sessions/<own id>")` and `api.post("/api/emergency")` wipe the device (DOM, memory, push
  subscription, Cache Storage, local and session storage, service worker) and reload (the Notfall-Sperre
  without reload, to show its result).
- `PATCH /api/settings {idle_lock_minutes}` updates the client idle timer.

### Idle lock, privacy cover, screens (app.js; nothing for pages to do)

- After `idle_lock_minutes` (default 5) without a real tap, key or wheel, and when the app comes back
  after that time, the shell empties the view and its memory **first**, then shows the lock screen
  (password with Face ID autofill, „Entsperren", „Abmelden"). The server locks independently.
- While someone uses the app without causing requests (reading, scrolling), the shell sends one
  `GET /api/onboarding` with the activity header at most once a minute, so the server's idle timer
  follows real input. Timers never do.
- When the app goes to the background an opaque cover with the app mark hides the screen.
- Blocked screens: `migration`, `remote_lock` (with the Notfall-Sperre result if this device started it),
  `password_change`, `serve_unverified` (retries every 15 s), every self-check id (finding and „Lösung"
  from the server's `detail`), the network gate (empty 403: „Von diesem Gerät nicht erreichbar") and
  an unreachable Mac („Mac nicht erreichbar", last contact time, retries every 30 s).
- Deep links survive login and unlock only for a known route (else `#/start`).
- Test copies: the login shows the „Testversion" notice and, when the server reports it, the demo
  password with „Einsetzen".

### `lib/jobs.js`

```js
import { followJob, jobSummary, cancelJob } from "../lib/jobs.js";
```

- `followJob(job, {quiet})` → Promise<final job>: toast „DKB wird aktualisiert …" (not with `quiet`),
  polls `GET /api/jobs/{id}` every second **passively**, toast „DKB: aktualisiert (3 neue Buchungen)."
  when done, a sheet with the fixed German error otherwise (sentence per `error_kind`, contract §5.4,
  and a link to the Bankverbindungen for `consent`). A job never asks anything: there is no prompt.
- `jobSummary(result)` → „3 neue Buchungen, 2 Konten". `cancelJob(id)` → POST `/api/jobs/{id}/cancel`.

### `lib/push.js`

```js
import { pushStatus, enablePush, disablePush, pushDevices, confirmPushDevice, removePushDevice, sendTestPush, PUSH_HELP } from "../lib/push.js";
```

| Helper | Does |
|---|---|
| `pushStatus()` | → `"unsupported" \| "needs-install" \| "denied" \| "off" \| "on"` for this device |
| `enablePush()` | **call directly from a tap.** Permission, then removes any old subscription, subscribes with the server's key and sends it; the step-up sheet comes by itself. Cancelled or failed: the new browser subscription is removed again. Throws `Error`/`ApiError` with a German message |
| `disablePush()` | removes this device on the server and in the browser |
| `pushDevices()` | GET `/api/push` → `{available, public_key, amounts, devices: [{id, label, created, host, confirmed, current}]}` |
| `confirmPushDevice(id)` | „Bestätigen" (this device may show amounts); step-up by itself |
| `removePushDevice(id)` | „Entfernen" (no step-up) |
| `sendTestPush()` | „Probe-Mitteilung" → `{sent}` (a locked vault asks for the password by itself) |
| `PUSH_HELP[status]` | German help text for `needs-install`, `unsupported`, `denied` |

On every start after login or unlock the shell drops a stale subscription (`POST /api/push/check`, key
comparison) and unregisters every service worker that is not exactly `/sw.js` with scope `/`.

### `sw.js`

Caches only a fixed list of shell files (never `/api/`, never `pages/`), network first. Push
notifications show only its own fixed text per `kind` (api-contract §4; unknown → „Neuer Hinweis";
payload `title`/`body` ignored; `amount_cents` formatted here). A tap opens only `<origin>/#/…`
(`safeTarget`). Node tests: `tests/web/sw.test.mjs`.

## 4b. Shell exports (`app.js`)

```js
import { setTheme, themeValue, EMERGENCY_STEPS, EMERGENCY_STEP_ORDER, emergencyStepItems } from "../app.js";
```

| Export | Does |
|---|---|
| `themeValue()` | the „Darstellung": `"auto"` \| `"light"` \| `"dark"` |
| `setTheme(value)` | sets it (`ks-theme`, theme-color metas, the sidebar control); anything else means `"auto"`. The one implementation for every page |
| `EMERGENCY_STEPS`, `EMERGENCY_STEP_ORDER` | the frozen Notfall-Sperre step texts (api-contract §3.1): `{key: {value: [text, ok] \| null}}` and their display order |
| `emergencyStepItems(steps)` | `steps` of a Notfall-Sperre result → `[{key, text, ok}]` in order; unknown keys/values and silent steps are left out |

## 5. Charts (`lib/charts.js`, dataviz rules, design-spec §4.13)

```js
lineChart(el, {points: [{x: "2026-12-10", y: cents, events: [{name, amount}]}], height: 96 | 140 | 200,
  axis: "right" | "none", markers: [{index, label}], threshold: {value, label}, format,
  onScrub(point | null, index), onTap(), ariaLabel: "Tiefster Stand 4.820 € am 22. Dezember", xLabel(point, i)});
columnChart(el, {data: [{label: "Nov.", title, value, rows: [{name, value}], running}], selected,
  onSelect(i), average: {value, label}, height: 160, ariaLabel});
meter(ratio, "ok" | "warn" | "over" | "neutral", tick, {valuetext, dense});
meterPair({money, moneyState, time, moneyText, timeText});
rankBar(ratio);                     // inside .item .body, one hue for the whole list
tableView(headers, rows, numericCols);  // „Als Tabelle" – every chart needs one
groupColor(key);                    // "var(--cat-…)"; GROUP_COLORS, OTHER_COLOR, seriesColor, legend, segmentedBar: compat only
```

- Line chart x axis: first, middle and last date as „30. Jan." – no year, so they fit a phone. Only when the
  range crosses a year boundary does the last label carry the year („31. März 2027"). The middle label is
  left out when it would touch a neighbour. A first point today reads „heute". Pass `xLabel` for other labels.
- Column chart: the y axis tops out at the next round value (4.066 € → 5.000 €). The Ø line lies under the
  selected column's value label (which moves just above the line when the line would strike through it);
  the „Ø …" label sits at the line's right end, at its left end when it would touch the value label, and
  under the line when both would. Chart texts never catch taps.
- `tableView()` keeps its rows in an inert `<template>` and fills them in when „Als Tabelle" is opened; a
  closed table has no layout box. Pass all rows – no page needs its own `toggle` code.
- `meter(…, "over")` fills its whole track; inside `meterPair` an „over" Geld bar keeps its own width.
- Tooltip labels (`.chart-tip .tip-label`) wrap instead of running out of the 240 px box.

- Compact line (`axis: "none"`): no ticks; the first and last marker labels become captions under it.
  The threshold is drawn only when the data comes within 10 % of it.
- Pass 6 columns below 1000 px, 12 above (each slot must stay ≥ 44 px wide).
- Markup: `<div class="card"><figure class="chart-card"><figcaption><span class="chart-title">…</span>
  <span class="chart-sub">…</span></figcaption><div class="chart" id="…"></div>${tableView(…)}</figure></div>`.
- Refetch: put `.is-stale` on the chart (opacity .5) until new data arrives; no skeleton.

## 6. Formatting (`lib/format.js`)

New: `eurWhole(cents, {sign})` „1.991 €" · `eurAxis(cents)` „28 Tsd. €" · `eurSpoken(cents)` „6.374,14 Euro" ·
`dateShortDE(iso)` „23. Dez." (year only if not this year) · `relDay(iso)` „heute … in 3 Tagen", else the date ·
`weekdayShort(iso)` „Mi." · `dayHead(iso)` „Heute, Di. 1. Dez." · `periodLabel(start, end)` „27. Nov. – 23. Dez." ·
`pctWords(ratio, {more, less})` „12 % weniger" („genauso viel" at 0) · `timeHM(isoUtc)` „9:12" ·
`agoShort(isoUtc)` „vor 2 Std." · `maskIban(iban)` „DE…1234" · `todayISO()`.
Unchanged: `eur(cents, {sign, round})`, `eurParts`, `dateDE`, `dateShort`, `dayLabel`, `relativeDays`,
`monthLabel`, `shiftMonth`, `currentMonth`, `pct` (now with a no-break space), `timeAgo`, `parseEuro`,
`centsToInput`, `INTERVALS`, `ACCOUNT_TYPES`, `MONTHS`, `WEEKDAYS`. Minus is always U+2212.

## 7. Shared pieces (`lib/shared.js`, `lib/onboarding.js`)

- `txRow(tx, {showDate, showAccount})` – `<button class="item tx-row" data-tx>`. Income green with „+";
  transfers and not-counted bookings grey **without** „+"; a 13 px receipt glyph (`role="img"`,
  „Beleg vorhanden") under the amount when `tx.emails > 0`. `txListByDay(items)` – `.group-head.day-head`
  + `.group` per day (make the heads sticky in your page CSS).
- `openTransaction(id, {onChange})` – the booking sheet of §5.5.2 (category with the learning card,
  note, tags, „Belege aus dem Postfach", „Text des Absenders", details with masked IBAN, switches, rename,
  delete). Receipts (`tx.emails[]`): receipt glyph, the `subject_text` under the label „Betreff (Text des
  Absenders)" (third-party text, as text only), meta „{sender_domain} · {date}". Resolves on close.
- `pickCategory({title, current, kind, groups, strict})` → id. `groups: true` adds a selectable „Ganze
  Kategorie" row per group (the group's own id, e.g. for budgets) and implies `strict`: only groups of
  exactly `kind`, no neutral group (Sparen & Umbuchungen). Without `strict` the neutral groups stay listed,
  because a booking may belong there.
- `pickAccount({title, current, filter})` → id · `accountMenu(anchorEl, current)` →
  `""`\|`"shared"`\|`"private"`\|`"<id>"`\|undefined.
- `attentionRows(attention)` – `.group.attention`, one row per connection whose `status_kind` is
  `auth_needed`, `error` or `setup` (`GET /api/overview` `attention` or `GET /api/connections` items):
  „{name}: Freigabe nötig" / „… Abruf fehlgeschlagen" / „… Einrichtung fehlt" (the name as text), meta = the
  server's `error` / `error_text`, button „Ansehen" → `#/konten/verbindungen?login={id}`. Never „Anmelden".
  `ATTENTION_TITLES`, `needsAttention(connection)` for counts and filters.
- `categories()`, `accounts()`, `invalidateCaches()`, `accountOptions()` – unchanged.
- `showWelcome({replay})` → `"connect"`\|`"demo"`\|`"later"` · `showHomeScreenHelp()` → `"now"`\|`"later"` ·
  `isIOSSafariNotInstalled()`. The shell shows the welcome once after login (server flag `intro_seen`).

## 8. Class catalogue (markup without a helper)

- Card header link (Prognose card): `<a class="card-link" href><span><span class="t">Prognose</span><span class="s"> · Alltagskonten, 60 Tage</span></span>${CHEVRON}</a>`
- Hint row (§4.21): `<a class="item hint" href><span class="hint-tile warn|alert|good">${icon}</span><span class="body"><span class="title">…</span><span class="text">…</span></span><button class="hint-x" aria-label="Hinweis ausblenden">${icon("close")}</button></a>`
- Checklist (§4.24): `.group.checklist` with `.item` (`.done` for finished steps), lead `<span class="check-circle [done]">${icon("check", {stroke: 3})}</span>`, current step ends with `.btn.small`.
- Trust line: `<p class="trust-line">Stand: heute, 9:12 · alle Konten aktuell <button class="btn plain">Aktualisieren</button></p>`
- Stat tiles: `.tiles[.three] > .tile > .label + .value + .delta[.good|.bad]`.
- Wallet strips (Konten only): `.wallet[role=list] > a.wallet-strip[style="--acct: var(--acct-giro); z-index: n"] > .ws-top (icon, .ws-name, .ws-balance) + .ws-sub`.
- Forms in sheets: `.form-group > .form-row` (`label` + control, or `button.form-row.as-button` with `.label` + `.form-value`), `.section-foot` for explanations, `.field-error` for validation (with `aria-invalid`).
- Sheet hero (booking/contract): `.sheet-hero` > `avatar(…, {size: 56})`, `.merchant`, `.sheet-amount[.pos]`, `.meta`, `.tag-row`.
- Buttons: `.btn` (secondary tint), `.primary`, `.block`, `.plain[.strong]`, `.small`, `.danger[.filled]`, `.icon`; `.menu-btn`.
- Legacy classes still styled (§4.30) – do not use them in rebuilt pages: `.page-head`, `.card-head`, `.section-title`, `.badge.*`, `.kpis/.kpi`, `.list-day`, `.btn.ghost`, `.linklike`, `.an-back` …, and the utilities `.muted .faint .small .tiny .row .stack .grid .mt-*`. (`.callout.*` is still used for notices.)

## 9. Testing your page

- Server with demo data on your own port (password `kassensturz-test`):
  `…/scratchpad/tools/serve-demo.sh <port> <repo-dir>` (prefix `KASSENSTURZ_TEST_INSTANCE=1` for a
  Render-like test copy). Stop it with `kill $(cat …/tools/run/<port>.pid)` and check with
  `curl -s localhost:<port>/api/health` (no answer = stopped).
  Start it with output redirected (`> /dev/null 2>&1`), otherwise a pipe keeps the shell waiting.
- **The gate** (design-spec §8.3), one command per page package:
  `NODE_PATH=$(npm root -g) node …/scratchpad/tools/gate.js <port> <outdir> <route…>`
  (routes without `#/`, e.g. `start ausgaben/budgets "buchungen?q=rewe"`). It logs in through the real
  form, marks onboarding as seen through the API, and per route saves full-page screenshots
  `<route>-mobile-light|mobile-dark|desktop-light|mobile-text130|mobile-reduced-motion|mobile-forced-colors.png`.
  It reports console and page errors, CSP violations (the server's real CSP), visible or labelled
  „NaN"/„undefined"/„null"/„[object", `scrollWidth > 390` and elements sticking out on the right,
  hit areas below 44 × 44 (own box, its `<label>`, or the `::before`/`::after` extension of the shared
  classes; links inside running text are exempt), and content hidden under the tab bar at the end of
  the page. Exit code 0 = clean, 1 = findings (listed in German), 2 = the gate could not run. **Look at
  every image yourself** – the gate cannot judge design. It presses Shift once per page, because the
  server locks a session after 5 minutes without real input.
- Plain screenshots: `NODE_PATH=$(npm root -g) node …/tools/shots.js <port> <outdir> both both <routes…>`.
  Your own Playwright scripts must skip the welcome sheet:
  `context.addInitScript(() => localStorage.setItem("ks-intro-seen", "1"))` (§6.8), and press a key now
  and then (`page.keyboard.press("Shift")`) if they run longer than 5 minutes.
- Not covered by the gate: every chart with „Als Tabelle", an answer-sentence `aria-label` and a
  hover/focus tooltip; copy exactly as in the spec; tokens only in page CSS.
- Shared pieces have their own Chromium test, `tests/web/browser_shared.cjs` (run by
  `tests/test_web_shell.py`): page lifetime under view transitions, menus in sheets, sheet heads,
  search field, chips, copy, „Als Tabelle", attention rows, booking rows and receipts.

## 10. Open decisions (for the lead)

- **Adaptive subtitles** (§4.4) want a persistent visit counter `ks-visits`, and the welcome a
  persistent `ks-intro-seen`; security-model §3.12 allows only `ks-theme` in `localStorage`. The
  foundation therefore counts visits in `sessionStorage` (explain for the first 3 visits of each app
  session, then context) and relies on the server flag `intro_seen` for the welcome. Allowing the two
  keys (no financial data in them) is a one-line change in `lib/dom.js` / `lib/onboarding.js`.
- Per-tab stacks are kept in memory (not `sessionStorage["ks-tabs"]`): they may contain search
  queries; the idle lock and every logout clear them.
- F2 stores no deep link (the URL keeps it through login and unlock), so `ks-theme` is the only
  `localStorage` key that is ever written.
