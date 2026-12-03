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
  //         back(), closeModal(), state {demo, test_instance, has_data, intro_seen},
  //         remember(route.path, {rows}) (in memory only, gone with every wipe: what the page needs to
  //         draw the same content on its next visit)
  // route.restore: {y, rows, skip} | null – set when the shell will put the old scroll place back
  //         (a tab tap back to a root page, or a pop via ‹ / browser back). The shell scrolls to `y`
  //         only after render resolved; set `skip = true` when the same content cannot come back.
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
  never in a sentence that reads like a system message; the purpose is shown as „Verwendungszweck (Text des
  Absenders)", a receipt subject as „Betreff (Text des Absenders)" with the meta „E-Mail von {domain} · {date}".
- **Words** (design-spec §1.4, lead decisions 5 and 8): „übrig" only for budgets („noch 122 € übrig"); income
  minus expenses is the „Bilanz". Nothing may sound like moving money: „Lesezugriff bei der Bank erlauben",
  „In Mail öffnen", „Als Budget", „zurücklegen" – never „freigeben", „übertragen", „senden" or a button „+ 170 €".
- **Colours**: blue only for what can be tapped (and chart lines, which show values); meters are graphite
  (`--meter-fill` = `--data-ink`); amber (`--warning-text`) for „mehr als üblich", red (`--critical-text`) only
  below zero or over budget (`hero` delta / stat tile `.delta.alert`).
- **No „…" on primary labels** (W08): tab labels shrink (to 10 px) and wrap, sheet titles wrap between words,
  settings row titles and category names wrap. Only the intended list-row truncation ends in „…": a row's
  single-line meta, the name in booking, contract and coming-payment rows and the booking sheet's value rows.
  A settings row's value never ends in „…" and never squeezes its title inside a word: when the title's longest
  word and the whole value do not fit side by side, `fitSettingRows()` (lib/dom.js) gives the row `stack-value`
  and the value goes under the title, as in iOS value cells (PH-10); an account name may take two lines in a list (`.acct-row`, the wallet card) and one
  line in a contract's meta (`.vt-meta-acct`) before „…" (QA-17). The gate (`tools/gate.js`) checks this at 100 %
  and 130 % text.
- **Copy slips** (round 3, D05, D17; tests in `tests/test_web_shell.py`): German double quotes „…“ everywhere, never
  ‚…‘; „im Monat" in sentences and rows, „pro Monat" only in heads (a hero label, a group head), never „/ Monat";
  status words in a tag lowercase („erreicht", „bestätigt"), sentence case at the start of a line; „Partnerin oder
  Partner" in sentences (a label such as „Partner/in" may stay); one label per switch everywhere („Rücklage von
  „Noch frei“ abziehen").
- **One glyph per concept** (D09): take the picture of Apple Pay, Bankverbindungen, the Rückblick and a price
  increase from `GLYPH` in `lib/dom.js` (`card`, `link`, `calendar`, `arrow-up-right`), never another one.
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
- **Names only where a role allows one** (round 2, W11; axe `aria-prohibited-attr`): never `aria-label` or
  `aria-labelledby` on a `<p>`, `<div>`, `<span>`, `<code>`, `<strong>` … without a role – VoiceOver reads it
  unreliably. A spoken amount goes into `<span class="sr-only">11,99 Euro im Monat</span>` with the digits in
  `<span aria-hidden="true">` (as `hero()` does; „≈" is spoken „etwa"); a named box gets a role (`status`,
  `group`, `img`, `radiogroup` …). A test scans every template (`tests/test_web_shell.py`).
- German copy exactly as in the design spec; no English UI words.

## 4. Helpers (`lib/dom.js`)

Unchanged: `html`, `raw`, `esc`, `mount`, `on(root, type, selector, fn)`, `$`, `$$`, `formData(form)`.

| Helper | Returns / does |
|---|---|
| `icon(name, {size, filled, cls, stroke})` | inline SVG; unknown names → `dots`; `ICON_NAMES` lists all (§4.27 set + category glyphs, old aliases work) |
| `CHEVRON`, `LOGO` | 9 × 15 row chevron (rows that open a page); the app mark on `--tint-fill` |
| `pageHeader({title, subtitle, actions, settings = true, back, inline, modal, attention})` | navbar + title row + subtitle + demo pill + sentinel (§4.4). `subtitle`: string or `{key, explain, context}` (adaptive). `actions: [{icon, label, href \| action}]` (round buttons, `data-action`). Gear added on root pages; `back: {label, href}` makes a detail page; `modal: true` = Einstellungen root with „Fertig" |
| `setAttention(count)`, `gearLabel(count)` | gear dot + aria-label for connections that need the owner (Übersicht/Konten call it, or pass `attention` to `pageHeader`). Label: „Einstellungen – 1 Bankverbindung braucht deine Aufmerksamkeit" (fits `auth_needed`, `error` and `setup`) |
| `hero({label, cents \| whole, size: "lg"\|"md", status: {tone, text, extra}, delta: {dir, good, text}, explain, link: {label, action \| href}, valueLabel, id})` | the one number (§4.5). Cents at half size in `--ink-2`; negative values red; `link.action` → `data-action`. Screen readers read the spoken value from a hidden span (never an `aria-label` on the `<p>`) |
| `setHeroExplain(root, text \| null)` | temporary explain text while scrubbing; `null` restores the original nodes (a second line stays) |
| `section({title, link: {label, href, aria}, count, body, foot, id, cls})` | `.section` with head and footer. `link.aria`: a longer name that **starts with the visible words** („Alle" → „Alle Zahlungen der nächsten 7 Tage", WCAG 2.5.3) |
| `group(rows, {footer, tag, cls})` | inset grouped list |
| `fitAmounts(root)` | QA-05: a `.hero-value`, `.tile .value` or `.sheet-amount` wider than its box gets a smaller font until it fits (≥ 12 px); never „…" on an amount. The shell runs it after every render and on resize; call it yourself after redrawing content in place |
| `demoAllowed(state)` | OWN-01: may this installation offer sample data? `shellState.demo_allowed` (GET /api/onboarding; false on the owner's Mac); without the field only a test copy. Never show „Beispieldaten laden/ansehen" when false |
| `dateField({id, name, label, value, required, min, max})` | the German date row; `min`/`max` ("YYYY-MM-DD") are the range the server accepts (QA-14) |
| `groupHead(title, {end, cls, id})` | the head above a group (day heads, categories, buckets) with `end` text at the right; looks like `.group-head` and is a level-3 heading (`role="heading" aria-level="3"`). Every group head is one |
| `dateField({id, name, label, value, required})` | a date row: the value as German text („2. Dez.") with the native date input laid over it, transparent, so an iPhone in English never shows „12/02/2026"; a tap opens the picker. Use it instead of a bare `<input type="date">` in sheets |
| `fitMetas(root)` | drops the last „ · " segment of a one-line row meta when less than about three letters of it would show (never a meta that ends in a lone „…"). The shell runs it after every render; call it after you add rows yourself |
| `submitState(button, {busy, ready})` | the „Sichern" of a sheet form: dimmed while the form is incomplete but still tappable (your `save()` then marks what is missing and focuses the **first** such field); it then carries `aria-disabled="true"` for VoiceOver (PH-09; never the `disabled` attribute); really disabled only while it saves |
| `hold(control)` → `release()` | while a switch or field saves: it keeps the focus and ignores taps (never `disabled`, which drops the focus onto the page) |
| `normalizeHeadings(root)` | a group head (level 3) right under the page title becomes level 2, so heading levels have no gaps; the shell runs it after every render and on every sheet |
| `focusKey(el)`, `refocus(root, key)`, `focusTitle(root)` | keep the focus across a re-render: remember the focused control (id, name, data-*, segment or chip value, aria-label, text), draw, put it back. `app.refresh()` and the booking sheet do it; a page that re-mounts a part of itself can too. `focusTitle` focuses the view's h1 (or a sheet's title) |
| `row({lead, title, titleGlyph, meta, amount, amountTone, end, endMeta, href, action, data, chevron, kind, value, cls, label})` | `.item`: `<a>` with `href`, `<button data-action>` with `action`, else `<div>`. `amount` = cents (signed, income green) or text; `kind`: `data`\|`setting`\|`plain`\|`danger`; chevron defaults to on for `href` |
| `avatar(groupKey, icon, {size: 29\|36\|56})` (compat `avatar(g, i, true)`) | tinted category squircle |
| `monogram("DKB", {size})`, `iconTile(name, {tint, tone})`, `dateTile(iso)`, `statusDot(tone)` | row leads; icon tiles are grey (`tint: true` only for an action row such as Konten › „Konto verbinden") |
| `tag(tone, text, iconName)` | `good`\|`warning`\|`critical`\|`neutral`\|`shared`, glyph + word |
| `disclosure({title, lead, meta, amount, body, open, id})` | disclosure row + collapsible body |
| `segmented({name, options: [{value, label}], value, label, fit, panel})` | emits bubbling `change` CustomEvent (`event.detail.value`) on `[data-seg=name]`; ←/→ work. A pure choice is a radio group (`role=radio`, `aria-checked`); only a control that switches a panel passes `panel` (the panel's id): then it is a tab list with `aria-controls`, and the page gives the panel `role="tabpanel"` (Verträge). `fit: true`: the labels shrink (to 11 px at most, like iOS) so the longest one fits its segment instead of ending in „…" (settings cells; the desktop sidebar uses a menu row „Darstellung  Automatisch ⌄" instead); the control must take its width from its container (block, grid cell, stretched flex item). `--seg-fs` caps the size (default 15 px) |
| `chips(items, {name, radio, label, wrap})` | items `{label, value, active, menu, removable}`; radio chips emit `change` on `[data-chips=name]`. With `label` the row is named: `role="radiogroup"` with `radio`, else `role="group"` („Aktive Filter"). A chip's `<span>` label is inline-flex with a 6 px gap (glyph + word). Removable chips (active filters) are calm: fill background, ink text, ✕ in `--ink-2`; the label is `button.chip-main[data-value]` (≥ 44 px wide), the ✕ `button.chip-x[data-remove=value]` (44 × 44) |
| `menu(anchorEl, [{value, label, checked, danger, separatorBefore}], {label})` | popover → Promise<value \| undefined>. Inside a sheet it lies above the topmost sheet (and below toasts), so it can be used in sheets. It stays 8 px inside the safe areas and never covers its anchor: below, else above, else on the side with more room, scrolling (PH-05) |
| `switchRow({name, label, help, checked, disabled})`, `amountInput(name, cents, {label})`, `searchField({name, placeholder, value, cancel})` | form pieces (§4.19); the search field has clear + phone „Abbrechen" built in. The field sits in a `label.search-hit` that is a 44 px target (no band needed around it), the ✕ is 44 × 44 |
| `sheet(title, content, {detent = "auto", lead, trail, foot, onClose, wide, dismissible, className, ariaLabel, opener})` | → `{element, body, foot, close(value), done, setTitle, setDetent, markClean, markDirty}`. `"auto"` is medium when the content fits, else as tall as the content needs up to the large size (no empty band above the foot). `opener`: where the focus returns (default: what had the focus, or what had it when `busy()` started). Tab stays inside the sheet (only visible, not inert controls count). When even the title's longest word does not fit between lead and trail (large text), the title takes its own row under them. With the keyboard open the sheet sits on top of it (`--kb`). `lead`/`trail` = `{label, action(sheetApi) \| "close", strong, disabled}`; no trail = close circle. With a `lead`, edits make an overlay tap, Escape and a lead without its own action („Abbrechen") ask „Änderungen verwerfen?". Old content keeps working: `[data-close]` closes, `.sheet-actions` is styled. The grabber is a 44 × 44 target (sheet edge into the middle of the title row; lead/trail buttons stay on top); lead and trail keep their width and a long title wraps between words onto a second, balanced line (never „…", also at 130 % text) – pages need no head or grabber rules |
| `closeAllSheets({all, silent})` | the shell's: a route change keeps a sheet with `dismissible: false` (the welcome sheet must be answered); `all: true` closes every sheet (wipe, logout); `silent: true` (idle-lock wipe) swallows the events the removal fires, so no „change" handler of an open sheet saves anything |
| `actionSheet({title, message, actions: [{label, value, danger, bold}], cancel})` | → Promise<value \| undefined>; desktop: centred alert |
| `confirmDialog(title, text, {confirm, danger})` | → Promise<boolean> (compat) |
| `toast(message, {error, action: {label, onClick}, timeout})`, `showError(error)` | glass toast, at most 2; a new toast with an action removes every older one with an action (only the newest „Rückgängig" can be tapped). The `role=status` host exists from the start (`ensureToastHost()`); an error is `role=alert`; the timer pauses while the toast is hovered or focused; a toast with an action stays at least 10 s |
| `busy(button, asyncFn)` | spinner replaces the leading glyph, width locked, `aria-busy`; the button keeps the focus (`aria-disabled`, taps ignored) instead of becoming `disabled` |
| `copyText(text, {message = "Kopiert.", error = COPY_FAILED})` | clipboard (fallback: `execCommand`) → Promise<boolean>: `true` only when it was copied, never a success toast when it was not. Toasts `message` on success and `error` (an error toast) on failure; `null` leaves the toast to you. Call it from a tap |
| `emptyState({icon, title, text, action, level})` | `action` = markup or `{label, href \| action, primary}`; the title is an `h2` (`level: 3` inside a section); every button of it has the same width; compat positional form |
| `skeleton("list" \| "hero" \| "start" \| n)` | whole-page shapes; a number = only n rows (inside a page). The box is `role="status"` with a `.sr-only` „Wird geladen" (no `aria-label` on the `<div>`) |

Class rules that pages no longer repeat: `.section-link` is ≥ 44 px wide (short „Alle"); `.item.date-lead`
rows are 60 px (8 px padding); in `.item.setting` the title keeps its width and a long `.value` gives way
first (ellipsis), and the title itself wraps instead of ending in „…". The settings-row wrap rule: a
settings row **without** a `.value` (a lead, a check, a radio or a chevron only) gives its body normal
flex-shrink (`.item.setting:not(:has(> .value)) > .body { flex: 1 1 auto }`), so a long meta wraps inside
the row instead of running out of it; with a value, the body keeps its width (shrink weight 0.001) and the
value gives way. Links inside running text (`.section-foot a`, `p a` that is not a `.btn`) are underlined;
`.chips` snap at the gutter (`scroll-padding-inline`); `.chart-captions` is one left-aligned caption whose
parts stay on one line each; `button.section-link` is a section head link that opens a sheet (Ausgaben ›
„Größte Händler" › „Alle"); `.item.current` is gone. `.item.date-lead` rows put title and amount on the
first line and the meta across the full width below (two lines rather than „…"). Wrap a „›" that is part
of a link's text in `<span aria-hidden="true">`. Fields never go below 16 px (iOS would zoom in). At large
text (1rem ≥ 28 px, `html.large-text`) rows stack (amount or value on its own line, starting exactly under the
title: 48 px in behind a 36 px avatar, 41 px behind a 29 px icon tile or small avatar; also a value laid out as a flex
box, such as the Apple-Pay card pickers with their chevron, and a settings value that stacks in a narrow row from
about 150 % text), form rows put the label above
the field, section heads wrap, row titles hyphenate long words („Kündigungs-frist", never inside a short
word) and subtitles and Hinweis texts show every line instead of „…"; a row's `.btn.small` takes its own line
under the text (40 px in past the lead icon, flush in a `.no-lead` row), and a Mac command chip puts the
command on its own full-width line (it still scrolls sideways) with „Kopieren" under it (W13b) – pages need no
rules of their own for it.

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
| no open session | while the lock, login or a blocked screen shows (and during a wipe) nothing goes out except `/api/auth/*`, `/api/emergency*` and `/api/logout-everywhere`; every other request never settles. `opts.outsideSession: true` is only for the shell's own read on the blocked screen |
| `opts.confirmText` | the sentence the password sheet shows for this action („Neue Geräte für Mitteilungen bestätigst du mit deinem Passwort.") |
| `ApiError` | `{message (German, show as is), status, data, offline, cancelled, stepUp}`. `status 0` + `offline`: no connection. `cancelled`: the person closed the password sheet, nothing changed (show nothing, or the message) |
| `qs(params)` | query string, skips empty values |
| `onApi("wipe", fn)` → unsubscribe | only for module-level caches outside `render()`: clear them in `fn` |
| `confirmPassword({text})` → Promise<boolean> | opens the shared „Mit Passwort bestätigen" sheet (POST `/api/auth/confirm`, Face ID autofill). Rarely needed: see step-up below |
| `logout()` | „Abmelden": ends the session, wipes the device, reloads. If the Mac is unreachable: wipes the device and shows the lock screen with an explanation (the cookie can only be removed by the server) |
| `logoutEverywhere({rotateWallet = true})` | „Überall abmelden" (switch „Apple-Pay-Link beenden", default on: the link ends, a new one is made with „Link erstellen"). Wipes this device and reloads |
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
- When the app goes to the background (hidden, pagehide, window blur) an opaque cover with the app mark hides
  the screen; it exists from the start and is only switched on by a class, so the app-switcher picture never
  catches the page. Focus or visible removes it (after the idle check, which wipes first).
- A real navigation sets `document.title` to „{h1} – Kassensturz" and moves the focus to the new page's
  title (or ‹ back on a detail page), unless the tab bar or sidebar keeps it. `app.refresh()` puts the focus
  back on the control that had it.
- After 300 ms without content the new view shows a centred spinner (never an empty page). It sits exactly where the
  boot spinner of `index.html` sits (fixed, centred, 28 px), and the first view after login starts with it, so there is
  one spinner from start to the first page (QA-18).
- An in-page notice that says „Keine Verbindung …" (and the shell's own offline notice) tries again by itself: on
  `online`, when the app comes back to the front and every 30 s while it shows. The shell taps the page's own retry
  button (`[data-retry]`, `[data-shell-retry]`); a script click is no activity of the owner. A page's load error is
  always `errorCard(title, error)` from lib/dom.js (FR4-10): one card, one `[data-retry]` the page listens to.
- A page whose render throws keeps a way out (QA-03): the shell draws the route's title with ‹ back (or „Fertig")
  and „Erneut versuchen". Pages catch their own load errors and show their header and an error card.
- `document.title` is „Kassensturz" on the lock, login and blocked screens and after every wipe (RT3-03).
- Face ID / password autofill (SW-08): a password that arrives in one piece (≥ 12 characters, not typed) sends the
  login or unlock form once by itself; after a failure only again once the field was emptied. Requests time
  out (8 s passive, 20 s normal, 120 s uploads and syncs) into the usual offline error, so „Mac nicht
  erreichbar" shows within about ten seconds. A page module that cannot be loaded shows the offline notice
  (Mac unreachable), reloads (a new version is on the Mac) or „Diese Seite ließ sich nicht laden." – never
  „Seite nicht gefunden".
- Updates: `<meta name="ks-build">` (written by the server, also into `sw.js`'s cache name) is compared with
  the server's start page on start, after unlock and when the app comes back (at most every 5 minutes): on the
  lock and login screens Kassensturz reloads, inside the app a toast offers „Neu laden".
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
| `PUSH_HELP[status]` | German help text for `needs-install`, `unsupported`, `denied` (on iOS: „… in den iPhone-Einstellungen: Mitteilungen › Kassensturz › Mitteilungen erlauben.") |
| `pushNeedsReenable()`, `PUSH_REENABLE_TEXT` | the subscription did not survive a new login while the permission is still granted (in memory only): the Übersicht and Mitteilungen show „Mitteilungen sind nach der neuen Anmeldung aus" with „Wieder einschalten" (calls `enablePush()` in the tap) |

On every start after login or unlock the shell drops a stale subscription (`POST /api/push/check`, key
comparison) and unregisters every service worker that is not exactly `/sw.js` with scope `/`.

### `sw.js`

Caches only a fixed list of shell files (never `/api/`, never `pages/`), network first with `cache: "no-cache"`;
after 3,5 s without an answer the cached copy answers and the cache is still updated. The cache name carries the
build id (`kassensturz-shell-__KS_BUILD__`, written by the server). A `cache: "no-store"` request (the update
check) is not touched. Push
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
- `meter(…, "over")` fills its whole track; inside `meterPair` an „over" Geld bar keeps its own width. „ok" and
  „neutral" meters are graphite on `--data-track` (9:1); the tick has a surface ring, so it shows on the fill too.
- `rankBar(ratio)`: a 4 px `--data-track` track with a lighter graphite value (`--data-soft`, ≥ 3:1 on the
  surface), at least 24 px for any value above zero.
- Tooltip labels (`.chart-tip .tip-label`) wrap instead of running out of the 240 px box.

- Compact line (`axis: "none"`): no ticks and no area fill (a drop does not read as a cliff); the marker labels
  become one left-aligned caption under it, in time order and joined by „ · ", each part on one line, wrapping
  between the parts. The one amount it needs goes into the caption: „Tiefster Stand 5.706 € am 23. Dez. ·
  Gehalt am 24. Dez.". The threshold is drawn only when the data comes within 10 % of it.
- The chart group carries the name (`ariaLabel`, one sentence; `sentence()` never ends in „Jan.."), the svg is
  `aria-hidden`; chart texts are `aria-hidden` (the column hit areas carry the words). Detail marker labels
  never cross the line (they try the other side, above the line's highest point, then the left); the Ø label
  never touches a column, and on 12 columns says over how many periods it averages („Ø 6 Monate: …").
- `meter(ratio, state, tick, {label, hidden, …})`: `label` names it; where the row already says the numbers,
  pass `hidden: true` (the meter is only a picture, nothing is read twice).
- Pass 6 columns below 1000 px, 12 above (each slot must stay ≥ 44 px wide).
- Markup: `<div class="card"><figure class="chart-card"><figcaption><span class="chart-title">…</span>
  <span class="chart-sub">…</span></figcaption><div class="chart" id="…"></div>${tableView(…)}</figure></div>`.
- Refetch: put `.is-stale` on the chart (opacity .5) until new data arrives; no skeleton.

## 6. Formatting (`lib/format.js`)

New: `eurWhole(cents, {sign})` „1.991 €" · `eurAxis(cents)` „28 Tsd. €" · `eurSpoken(cents)` „6.374,14 Euro" ·
`dateShortDE(iso)` „23. Dez." (year only if not this year) · `relDay(iso)` „heute … in 3 Tagen", else the date ·
`weekdayShort(iso)` „Mi." · `dayHead(iso)` „Heute, Di. 1. Dez." · `periodLabel(start, end)` „27. Nov. – 23. Dez." ·
`pctWords(ratio, {more, less})` „12 % weniger" („genauso viel" at 0) · `timeHM(isoUtc)` „9:12" ·
`agoShort(isoUtc)` „vor 2 Std." · `maskIban(iban)` „DE…1234" · `todayISO()` (the Mac's day once the shell ran
`setToday(onboarding.today)`, QA-19; relDay, dayHead and the year in dateShortDE follow it) · `monthShortDE("2026-09")` „Sept."
(„Jan.", „März", „Juli": the server's `label_short`, for month axes; Intl's stand-alone form drops the dot).
Unchanged: `eur(cents, {sign, round})`, `eurParts`, `dateDE`, `dateShort`, `dayLabel`, `relativeDays`,
`monthLabel`, `shiftMonth`, `currentMonth`, `pct` (now with a no-break space), `timeAgo`, `parseEuro`,
`centsToInput`, `INTERVALS`, `ACCOUNT_TYPES`, `MONTHS`, `WEEKDAYS`. Minus is always U+2212, and there is never a
„−0,00 €" (QA-09). `eurAxis` and the chart axes: „0 €" for zero, then „Tsd. €", from 1 Mio. „Mio. €", from 1 Mrd. „Mrd. €".

## 7. Shared pieces (`lib/shared.js`, `lib/onboarding.js`)

- `txRow(tx, {showDate, showAccount})` – `<button class="item tx-row" data-tx>`. Income green with „+";
  transfers and not-counted bookings grey **without** „+"; a 13 px receipt glyph (`role="img"`,
  „Beleg vorhanden") under the amount when `tx.emails > 0`. A joint-account booking says „Gemeinsam" in the
  meta (instead of the account name; never a bare glyph). A split booking (`split`) shows the split glyph and
  „aufgeteilt"; in a list about one category (`part_amount_cents`) the row amount is the part, with „Teil von
  {Betrag}" under it. `txListByDay(items)` – `.group-head.day-head` + `.group` per day (make the heads sticky in
  your page CSS).
- `openTransaction(id, {onChange})` – the booking sheet of §5.5.2: Kategorie (with the learning card; a split
  booking shows „Aufgeteilt auf n" and one row per part), „Aufteilen" (only with `can_split`; the parts sheet:
  category + amount per part, the last part takes the rest, „Sichern" only when it adds up, „Aufteilung
  entfernen"; PUT/DELETE `/api/transactions/{id}/split`), Vertrag (or „Als Vertrag merken" for an outgoing,
  counted booking: the Verträge page's „Vertrag hinzufügen" sheet with `from_transaction`), note, tags, then
  the switches „Zwischen deinen Konten" and „Nicht mitzählen" as their own group, „Belege aus dem Postfach",
  „Verwendungszweck (Text des Absenders)", details with masked IBAN, and „Weitere Optionen" (rename – „Nur diese
  Buchung heißt dann so." –, all bookings of the merchant, delete). Receipts (`tx.emails[]`): receipt glyph, the
  `subject_text` under the label „Betreff (Text des Absenders)" (third-party text, as text only), meta „E-Mail
  von {sender_domain} · {date}". Resolves on close.
- `budgetTotal(data)` → `{available, spent, left, count}`: equal to the rows (D01) – the server's `total` when its
  items carry `refunded` (spending clamped at 0), else the budgets that stand on their own added up here with the same
  clamped numbers their rows show. `budgetWords(b)` → `{left, leftText: „noch 122 € übrig" | „33 € drüber", ofText:
  „487 von 650 €", meta}`: the words of one budget, the same on every page (whole euros); „60 € erstattet" from
  `refunded`. `budgetSummaryRow({count, left, over, warn, cls})`: the one summary row of the Übersicht and Ausgaben
  („Alle 4 Budgets · zusammen noch 1.317 € übrig · im Plan", D08).
- `txTitle(tx)`: the row and sheet title – merchant, counterparty or „Unbekannt"; a transfer with
  `transfer_account_name` reads „Auf DKB Tagesgeld" / „Von DKB Girokonto" (SW-12). Rows dated after the Mac's today
  read „geplant · …" (QA-14).
- Booking sheet (round 3): a switch is held while it saves and shows the stored position again when the save failed
  (QA-01); „Fertig" closes only when the note is saved (or unchanged) – else the text stays with an inline error, and a
  save already on its way is reused (QA-02); „Für alle N" ends in one toast with „Rückgängig" (`undo_id`,
  POST /api/transactions/learn-undo, SW-09); „Aufteilen" and „Als Vertrag merken" are their own group (D19).
- `staleText(lastSyncAt)` → „Umsätze seit 3 Tagen nicht aktualisiert." / „… seit gestern …" / „Zuletzt
  aktualisiert: heute, 9:12." (calendar days, local time; "" for a missing or future time) ·
  `attentionMeta(connection)` → `staleText(last_sync_at)`, else the server's `error` / `error_text`.
- `pickCategory({title, current, kind, groups, strict})` → id. `groups: true` adds a selectable „Ganze
  Kategorie" row per group (the group's own id, e.g. for budgets) and implies `strict`: only groups of
  exactly `kind`, no neutral group (Sparen & Umbuchungen). Without `strict` the neutral groups stay listed,
  because a booking may belong there.
- `pickAccount({title, current, filter})` → id · `accountMenu(anchorEl, current)` →
  `""`\|`"shared"`\|`"private"`\|`"<id>"`\|undefined.
- `attentionRows(attention)` – `.group.attention`, one row per connection whose `status_kind` is
  `auth_needed`, `error` or `setup` (`GET /api/overview` `attention` or `GET /api/connections` items):
  „{name}: Freigabe nötig" / „… Abruf fehlgeschlagen" / „… Einrichtung fehlt" (the name as text), meta =
  `attentionMeta(c)`, button „Ansehen" → `#/konten/verbindungen?login={id}`. Never „Anmelden".
  `ATTENTION_TITLES`, `needsAttention(connection)` for counts and filters.
- `categories()`, `accounts()`, `invalidateCaches()`, `accountOptions()` – unchanged.
- **Mac commands** (lead decision 6, design-spec §4.29a): `commandBlock(cmd, {lead, help = true, cls})` – one plain
  sentence (`lead`, default `MAC_LEAD` „Das machst du einmal am Mac. Aus Sicherheitsgründen geht das nur dort.";
  `""` when your own sentence stands right above), the command in monospace on `--fill` with „Kopieren" in the same
  row (aria-label „Befehl … kopieren") and the plain „So geht das am Mac" (`macHelpSheet(cmd)`, the three Terminal
  steps; with the command it shows it large and step 2 „Tippe ein: {cmd} – oder füge ihn mit ⌘ + V ein …", OWN-11).
  `macHelpButton(cmd)` is that button alone (pass the command of the block beside it), `macCommand(value)` → the command or `null` (only
  `kassensturz …` words). One delegated listener copies and opens the sheet, also on the shell's blocked screens.
  Never write a command into a sentence, a footer or a row meta.
- `showWelcome({replay})` → `"connect"`\|`"demo"`\|`"later"` (without `demoAllowed()` the second button is „Später")
  · `showHomeScreenHelp()` → `"now"`\|`"later"` ·
  `isIOSSafariNotInstalled()`. The shell shows the welcome once after login (server flag `intro_seen`).

## 8. Class catalogue (markup without a helper)

- Card header link (Prognose card): `<a class="card-link" href><span><span class="t">Prognose</span><span class="s"> · Alltagskonten, 60 Tage</span></span>${CHEVRON}</a>`
- Hint row (§4.21): `<a class="item hint" href><span class="hint-tile warn|alert|good">${icon}</span><span class="body"><span class="title">…</span><span class="text">…</span></span><button class="hint-x" aria-label="Hinweis ausblenden">${icon("close")}</button></a>`
- Checklist (§4.24): `.group.checklist` with `.item` (`.done` for finished steps), lead `<span class="check-circle [done|na]">${icon("check", {stroke: 3})}</span>` (`na`: a grey dash for a step that is not possible on this device; it counts as done), current step ends with `.btn.small`, every other open step with the chevron.
- Trust line: `<p class="trust-line">Stand: heute, 9:12 · alle Konten aktuell <button class="btn plain">Aktualisieren</button></p>`
- Stat tiles: `.tiles[.three] > .tile > .label + .value + .delta[.good|.bad|.alert]` (`.bad` amber: worse than
  usual; `.alert` red: only a minus).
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
  classes; links inside running text are exempt), an `aria-label` on an element without a fitting role
  (§3 „Names only where a role allows one"), and content hidden under the tab bar at the end of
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
- The second review round's page items (W01–W23) have theirs, `tests/web/browser_round.cjs` (also run by
  `tests/test_web_shell.py`): late salary, Mindestlaufzeit, connect and CSV texts, push re-enable, 16 px
  fields, focus and names, large text, charts, dates, budgets, Konten, Hilfe, Buchungen and the welcome.
- Review round 3 (web part B) has `tests/web/browser_round3_b.cjs`: the account page (balance line, last
  bookings, settings below, depot), Konten (German months, Notgroschen in the minus, overdue goals), adding to a
  goal, Verträge (Rhythmus and Betrag, Demnächst, Rücklage), Mitteilungen, Apple Pay without a link, the Finanzguru
  import and the Mac help sheet. Where the demo lacks a state it rewrites one API answer with `page.route`.
  `test_every_web_module_parses` runs `node --check` on every module: two fixers declaring the same name in one page
  would otherwise only show as „Diese Seite ließ sich nicht laden.".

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
